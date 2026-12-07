use super::{error, libpq::Connection, observe, parse, source_rank, submit, Result};
use kernel_core::{Observation, Proposal, Taxonomy};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeMap;

/// Only single, scoped yes/no questions can share a ruling. Directory membership is insufficient.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Scope {
    chip: String,
    instance: String,
    platform: String,
    conditions: BTreeMap<String, String>,
    predicate: String,
    positive: String,
    negative: String,
}

impl Scope {
    pub(super) fn check_owner(&self, taxonomy: &Taxonomy, node: &str) -> Result<()> {
        if !taxonomy.owns_finding_scope(node,&self.chip,&self.instance) {
            return Err(error("scope_mismatch","the question is outside the chip and instance of this finding"));
        }
        Ok(())
    }
    pub(super) fn validate(&self) -> Result<()> {
        if [&self.chip,&self.instance,&self.platform,&self.predicate,&self.positive,&self.negative]
            .iter().any(|s| s.trim().is_empty()) || self.positive.trim()==self.negative.trim()
            || self.conditions.is_empty() || self.conditions.iter().any(|(k,v)| k.trim().is_empty() || v.trim().is_empty()) {
            return Err(error("invalid_scope","expected a complete scoped binary question"));
        }
        Ok(())
    }
}

fn coverage(db: &mut Connection, taxonomy: &Taxonomy, scope: &Scope) -> Result<Value> {
    let Some(ip)=taxonomy.device_ip(&scope.chip,&scope.instance) else {
        return Ok(json!({"ip_resolved":false}));
    };
    let ids=json!(taxonomy.browse_scopes(ip)).to_string();
    let rows=db.rows("WITH unseen AS (
        SELECT DISTINCT item FROM jsonb_array_elements_text($1::jsonb) item
        LEFT JOIN et_source_question q ON q.node=item
        WHERE NOT coalesce(q.policy ? 'finding_scope',false) AND
             (q.answer->>'status' IN ('adopted','conflict') OR (q.node IS NULL AND EXISTS
              (SELECT FROM et_visible_proposal p WHERE p.node=item AND p.knowledge_state='reviewed'))))
        SELECT jsonb_build_object('ip_resolved',true,'unscoped_count',(SELECT count(*) FROM unseen),
            'unscoped_questions',ARRAY(SELECT item FROM unseen ORDER BY item LIMIT 32))", &[&ids])?;
    parse(&rows[0])
}

fn different_board_criteria(previous: &str, incoming: &str) -> bool {
    let (Ok(a), Ok(b)) = (serde_json::from_str::<Value>(previous),serde_json::from_str::<Value>(incoming)) else {
        return false;
    };
    ["run_id","case","sha256"].iter().all(|key| !a[key].is_null() && a[key]==b[key]) &&
        a["criterion"].is_string() && b["criterion"].is_string() && a["criterion"]!=b["criterion"]
}

pub(super) fn record(db: &mut Connection, taxonomy: &Taxonomy, actor: &str, scope: Value,
                     source_ref: &str, quote: &str, outcome: bool) -> Result<Value> {
    let origin=std::env::var("ET_KERNEL_ATTEST_KIND").unwrap_or_default();
    let prefix=match origin.as_str() {
        "hardware" => "board-run:",
        "human" => "human-confirmation:",
        _ => return Err(error("attest_forbidden","requires the original hardware or human event channel")),
    };
    if !source_ref.strip_prefix(prefix).is_some_and(|s| !s.trim().is_empty()) || quote.trim().is_empty() {
        return Err(error("invalid_input","missing source identity or original statement"));
    }
    let spec: Scope=serde_json::from_value(scope).map_err(|e| error("invalid_scope",e.to_string()))?;
    spec.validate()?;
    let mut key=json!(&spec);
    let fields=key.as_object_mut().expect("Scope serializes to an object");
    fields.remove("positive");
    fields.remove("negative");
    let body=key.to_string();
    db.transaction(|db| {
        db.rows("SELECT pg_advisory_xact_lock(1481639252)", &[])?;
        let scopes=db.rows("SELECT node FROM et_source_question WHERE policy ? 'finding_scope'
            AND et_scope_key(policy->'finding_scope')=$1::jsonb ORDER BY node", &[&body])?;
        let first=scopes.first().ok_or_else(|| error("unknown_scope","no registered question with this exact scope"))?;
        for question in &scopes {
            spec.check_owner(taxonomy,question)?;
        }
        let owner=db.rows("SELECT node FROM et_field_finding WHERE scope=$1::jsonb LIMIT 1",&[&body])?;
        let node=owner.first().unwrap_or(first);
        let claim=db.rows("SELECT policy->'finding_scope'->>$2 FROM et_source_question WHERE node=$1",
                          &[node,if outcome {"positive"} else {"negative"}])?.remove(0);
        // Old receipts used run/case/predicate. Replays preserve the original proposal,
        // quote, source ID and any prior withdrawal while new assertions get scoped IDs.
        let legacy=source_ref.rsplit_once("/scope-sha256:").filter(|(_,hash)|
            hash.len()==64 && hash.bytes().all(|c| c.is_ascii_hexdigit())).map(|(old,_)|old).unwrap_or(source_ref);
        let prior=db.rows("SELECT jsonb_build_object('id',f.proposal,'ref',f.source_ref,'quote',p.body->>'quote','same',f.outcome=$4::boolean AND p.body->>'quote'=$5)
            FROM et_field_finding f JOIN et_proposal p ON p.id=f.proposal
            WHERE f.scope=$1::jsonb AND f.origin=$2 AND (f.source_ref IN ($3,$6)
              OR (($3=$6 OR p.body->>'quote'=$5) AND starts_with(f.source_ref,$6||'/scope-sha256:') AND
                  substring(f.source_ref FROM length($6)+1) ~ '^/scope-sha256:[0-9a-f]{64}$'))
            ORDER BY (f.source_ref=$3) DESC,(p.body->>'quote'=$5) DESC,f.proposal LIMIT 1",
            &[&body,&origin,source_ref,if outcome {"true"} else {"false"},quote,legacy])?;
        let existing=prior.first().map(|r|parse::<Value>(r)).transpose()?.filter(|prior| {
            !(origin=="hardware" && source_ref!=legacy && prior["ref"]==legacy &&
              different_board_criteria(prior["quote"].as_str().unwrap_or(""),quote))
        });
        let ref_used=existing.as_ref().and_then(|p|p["ref"].as_str()).unwrap_or(source_ref);
        let id=if let Some(id)=existing.as_ref().and_then(|p|p["id"].as_str()) {id.to_owned()} else {
            db.rows("SELECT 'finding-'||encode(sha256(convert_to(jsonb_build_array($1::jsonb,$2::text,$3::text)::text,'UTF8')),'hex')",
                       &[&body,&origin,source_ref])?.remove(0)
        };
        if existing.as_ref().is_some_and(|p| p["same"]!=true) {
            return Err(error("id_conflict","different evidence or outcome for the same source event"));
        }
        if db.rows("SELECT 1 WHERE et_allowed($1,$2)", &[&id,ref_used])?.is_empty() {
            return Ok(json!({"status":"withdrawn","source_ref":ref_used,"proposal":id}));
        }
        if existing.is_some() {
            return Ok(json!({"status":"linked","receipt":"already_present","source_ref":ref_used,"proposal":id,"node":node,"routes":scopes,
                             "ruling":source_rank::current(db,node)?,"coverage":coverage(db,taxonomy,&spec)?}));
        }
        let obs=Observation{id:format!("o-{id}"),source_ref:source_ref.to_owned(),text:quote.to_owned(),
                            scope:Some(node.clone()),source_context:None};
        observe(db,taxonomy,actor,&obs)?;
        let p=Proposal{id:id.clone(),observation:obs.id,node:node.clone(),claim,quote:quote.to_owned(),link:None};
        submit(db,taxonomy,actor,&p,None)?;
        db.rows("INSERT INTO et_field_finding(proposal,node,scope,origin,source_ref,outcome)
                 VALUES($1,$2,$3::jsonb,$4,$5,$6::boolean)",
                &[&id,node,&body,&origin,source_ref,if outcome {"true"} else {"false"}])?;
        let ruling=source_rank::refresh(db,node,actor,Some(&id))?;
        Ok(json!({"status":"linked","receipt":"created","node":node,"proposal":id,"routes":scopes,
                  "ruling":ruling,"coverage":coverage(db,taxonomy,&spec)?}))
    })
}
