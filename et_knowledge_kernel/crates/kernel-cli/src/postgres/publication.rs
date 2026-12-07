use super::{error, features, governance, libpq::Connection, manual_rows, parse, parse_rows, short, source_rank, svd, Result};
use crate::candidate::Action;
use kernel_core::Taxonomy;
use serde_json::{json, Value};

// Re-evaluate only the independently verified properties people already use.
fn seeds(db: &mut Connection, old: &str) -> Result<Vec<Value>> {
    parse_rows(db.rows("SELECT DISTINCT ON (i.source_ref,a.decision->>'property',a.decision->>'action',a.decision->>'value')
        jsonb_build_object('proposal',i.proposal,'source_ref',i.source_ref,'node',p.node,'proof',a.decision,'claim',i.claim)
        FROM et_short_input i JOIN et_candidate_attempt a ON a.id=i.accepted_attempt
        JOIN et_visible_proposal p ON p.id=i.proposal
        WHERE split_part(i.source_ref,'#',1)=$1 AND p.knowledge_state='reviewed'
        AND a.decision->>'verification_scope' IN ('svd_field','group_register_entry')
        AND et_allowed(p.id,i.source_ref)
        ORDER BY i.source_ref,a.decision->>'property',a.decision->>'action',a.decision->>'value',i.id", &[old])?)
}

fn recheck(db: &mut Connection, taxonomy: &Taxonomy, rows: &manual_rows::Rows, actor: &str,
           new: &str, seed: &Value) -> Result<Value> {
    let old_ref = seed["source_ref"].as_str().unwrap();
    let (_, name) = old_ref.split_once('#').ok_or_else(|| error("database_error","invalid stored SVD locator"))?;
    let locator = format!("{new}#{name}");
    let proof = &seed["proof"];
    let mut item = json!({"previous_proposal":seed["proposal"],"previous_ref":old_ref,"source_ref":locator,
                          "previous_fact":seed["claim"],"status":"unresolved","node":seed["node"]});
    let field = match svd::lookup(db,&locator) {
        Ok(field) => field,
        Err(e) if e.code=="unknown_svd_field" || e.code=="unknown_svd_peripheral" => {
            item["reason"]=json!(e.code); return Ok(item);
        }
        Err(e) => return Err(e),
    };
    let fact = if let Some(prop) = proof["property"].as_str() {
        field.properties.get(prop).map(|value|format!("{name} | {prop} | {value}"))
    } else {
        let action = if proof["action"]=="read" {Action::Read} else {Action::Write};
        let op = if action==Action::Read {"读回"} else {"写入"};
        let value = proof["value"].as_u64().ok_or_else(||error("database_error","missing group value"))?;
        let node = taxonomy.get(seed["node"].as_str().unwrap())?;
        features::svd_row(node,proof["group"].as_str().unwrap(),&field)
            .and_then(|row|row.effect(action,value).map(|effect|format!("{} | {op} {value} | {effect}",row.subject)))
    };
    let Some(fact) = fact else {item["reason"]=json!("property_or_scope_missing"); return Ok(item)};
    if db.rows("SELECT 1 WHERE et_allowed(NULL,$1)",&[&locator])?.is_empty() {
        item["reason"]=json!("source_withdrawn"); return Ok(item);
    }
    let receipt=short::apply(db,taxonomy,actor,&locator,&fact,short::Submission::Fact(rows))?;
    item["receipt"]=receipt.clone();
    if receipt["status"]=="linked" {
        if db.rows("SELECT 1 WHERE et_allowed($1,$2)",&[receipt["proposal"].as_str().unwrap(),&locator])?.is_empty() {
            item["reason"]=json!("proposal_withdrawn"); return Ok(item);
        }
        let unchanged = if let Some(prop)=proof["property"].as_str() {
            field.properties.get(prop).map(String::as_str)==proof["evidence"].as_str()
        } else {
            fact.rsplit_once(" | ").map(|(_,effect)|effect)==proof["effect"].as_str()
        };
        item["status"]=json!(if unchanged {"unchanged"} else {"changed"});
        item["fact"]=json!(fact);
    } else {
        item["reason"]=receipt["reason"].clone();
    }
    Ok(item)
}

pub(super) fn publish(db:&mut Connection, taxonomy:&Taxonomy, rows:&manual_rows::Rows, actor:&str,
                     id:&str, expected:u64, previous:&str, source:&str, reason:&str) -> Result<Value> {
    if id.trim().is_empty() || reason.trim().is_empty() || previous==source {
        return Err(error("invalid_input","expected two different registered editions, an ID and a reason"));
    }
    db.transaction(|db| {
        db.rows("SELECT pg_advisory_xact_lock(1481639252)",&[])?;
        let existing=db.rows("SELECT jsonb_build_object('matches',actor=$2 AND previous=$3 AND source=$4 AND reason=$5
            AND revision=$6::bigint+1,'revision',revision,'device',device,'changes',changes)
            FROM et_svd_publication WHERE id=$1",&[id,actor,previous,source,reason,&expected.to_string()])?;
        if let Some(row)=existing.first() {
            let mut receipt:Value=parse(row)?;
            if receipt["matches"]!=true {return Err(error("id_conflict","publication ID already used"));}
            receipt.as_object_mut().unwrap().remove("matches");
            receipt["receipt"]=json!("already_present"); return Ok(receipt);
        }
        let device=svd::device(source)?;
        if svd::device(previous)?!=device {return Err(error("invalid_input","SVD belongs to a different device"));}
        let revision:u64=parse(&db.rows("SELECT coalesce(max(revision),0) FROM et_svd_publication WHERE device=$1",&[&device])?[0])?;
        if revision!=expected || svd::active_source(db,&device)?!=previous {
            return Err(error("version_conflict","active edition or publication revision changed"));
        }
        let incoming=source.strip_prefix("svd:").unwrap();
        if !db.rows("SELECT 1 FROM et_withdrawn WHERE kind='edition' AND target=$1",&[incoming])?.is_empty() {
            return Err(error("source_withdrawn","incoming edition was explicitly withdrawn"));
        }
        let work=seeds(db,previous)?;
        let mut affected=governance::affected(db,"edition",previous.strip_prefix("svd:").unwrap())?;
        affected.extend(governance::affected(db,"edition",incoming)?);
        affected.sort(); affected.dedup();
        for (edition,active) in [(previous,"false"),(source,"true")] {
            db.rows("INSERT INTO et_svd_binding(source,device,active) VALUES($1,$2,$3::boolean)
                ON CONFLICT(source) DO UPDATE SET active=excluded.active",&[edition,&device,active])?;
        }
        let mut changes=Vec::with_capacity(work.len());
        for seed in work {
            changes.push(recheck(db,taxonomy,rows,actor,source,&seed)?);
        }
        for node in affected {
            source_rank::refresh_publication(db,&node,actor,id)?;
        }
        let next=revision+1;
        db.rows("INSERT INTO et_svd_publication(device,revision,id,actor,previous,source,reason,changes)
            VALUES($1,$2::bigint,$3,$4,$5,$6,$7,$8::jsonb)",
            &[&device,&next.to_string(),id,actor,previous,source,reason,&json!(changes).to_string()])?;
        Ok(json!({"receipt":"published","revision":next,"device":device,"changes":changes}))
    })
}

