use super::{error, libpq::Connection, parse, parse_rows, source_rank, svd, Result};
use kernel_core::{CatalogGroup, Taxonomy};
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::BTreeSet;

pub(super) const PREFIX: &str = "bound-feature-";

#[derive(Deserialize)]
struct Intake {
    proposal: Option<String>,
    node: Option<String>,
    proof: Option<Value>,
    source_ref: String,
    current: bool,
}

impl Intake {
    // Only independently verified, complete facts are witnesses. A cited page or function
    // can describe multiple incompatible operations and is not a semantic identity.
    fn witness(&self, db:&mut Connection, parent: &str) -> Result<Option<String>> {
        if !self.current || self.node.as_deref() != Some(parent) {
            return Ok(None);
        }
        let Some(proof) = &self.proof else {
            return Ok(None);
        };
        match proof["verification_scope"].as_str() {
            Some("svd_field") if proof["property"] == "字段说明" => {
                let Some(device) = proof["device"].as_str() else {
                    return Ok(None);
                };
                let active = svd::active_source(db,device)?;
                Ok(self
                    .source_ref
                    .split_once('#')
                    .filter(|(ver, _)| *ver == active)
                    .map(|_| {
                        json!([
                            parent,
                            "field_description",
                            self.source_ref,
                            proof["evidence"]
                        ])
                        .to_string()
                    }))
            }
            // manual_rows accepts only complete unconditioned enumerations. Preserve
            // the document version: equal words in an unrelated edition are insufficient.
            Some("manual_table_entry") => {
                Ok(self.source_ref.split_once('#').map(|(edition, _)| {
                    json!([
                        parent,
                        "table_entry",
                        edition,
                        proof["subject"],
                        proof["action"],
                        proof["value"],
                        proof["effect"]
                    ])
                    .to_string()
                }))
            }
            _ => Ok(None),
        }
    }
}

fn intake(db: &mut Connection, actor: &str, id: &str) -> Result<Intake> {
    let rows = db.rows(
        "SELECT jsonb_build_object('source_ref',i.source_ref,'proposal',i.proposal,
           'node',p.node,'proof',a.decision,'current',coalesce(p.knowledge_state='reviewed'
             AND p.version IS NOT NULL AND q.node IS NULL AND et_allowed(p.id,i.source_ref),false))
         FROM et_short_input i LEFT JOIN et_visible_proposal p ON p.id=i.proposal
         LEFT JOIN et_source_question q ON q.node=p.node
         LEFT JOIN et_candidate_attempt a ON a.id=i.accepted_attempt
         WHERE i.id=$1 AND i.actor=$2",
        &[id, actor],
    )?;
    super::required(rows, "own contribution", id)
}

pub(super) fn bind(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    parent: &str,
    label: &str,
    input: &str,
    support: &[String],
    seen: i64,
    cached: i64,
    target: Option<&str>,
) -> Result<Value> {
    taxonomy.get(parent)?;
    let label = label.trim();
    if label.is_empty() || seen < 0 {
        return Err(error(
            "invalid_input",
            "empty suggested feature name or invalid catalog revision",
        ));
    }
    db.transaction(|db| {
        // The same lock protects administrative layout changes. Re-read AFTER obtaining it:
        // concurrent contributors can reuse the committed witness despite a stale snapshot.
        db.rows("SELECT singleton FROM et_catalog WHERE singleton FOR UPDATE",&[])?;
        source_rank::lock_writer(db,parent)?;
        let mut revision: i64 = parse(&db.rows("SELECT coalesce(max(revision),0) FROM et_catalog_group",&[])?[0])?;
        let original = intake(db,actor,input)?;
        let mut feature = None;
        let mut member = None;
        let mut status = "pending";
        let mut reason = "no_verified_atomic_fact";
        let witness = original.witness(db,parent)?;
        if let Some(key)=&witness {
            let proposal = original.proposal.as_deref().unwrap();
            let matched=db.rows("SELECT jsonb_build_array(feature,proposal) FROM et_feature_member WHERE witness=sha256(convert_to($1,'UTF8'))",&[key])?;
            if let Some(row)=matched.first() {
                let (id,canonical):(String,String)=parse(row)?;
                if target.is_some_and(|t|t!=id) {
                    reason="conflicting_feature_target";
                } else {
                    feature=Some(id);
                    member=Some(canonical);
                    status="reused";
                    reason="same_verified_fact";
                }
            } else if let Some(id)=target {
                let available=db.rows("SELECT 1 FROM et_bound_feature b JOIN et_catalog_group g ON g.group_id=b.feature
                    WHERE b.feature=$1 AND g.definition->>'parent'=$2",&[id,parent])?;
                if available.is_empty() {
                    reason="unknown_feature_target";
                } else {
                    feature=Some(id.to_owned());
                    status="attached";
                    reason="existing_feature_new_fact";
                }
            } else if seen != revision || cached!=revision {
                reason="newer_catalog_without_matching_fact";
            } else {
                let existing_name=taxonomy.children(parent).any(|n| n.label==label || n.aliases.iter().any(|a|a==label));
                if existing_name {
                    reason="name_without_matching_fact";
                } else {
                    let id=format!("{PREFIX}{proposal}");
                    let group=CatalogGroup{id:id.clone(),label:label.into(),parent:Some(parent.into()),children:vec![],register_feature:None};
                    taxonomy.validate_group(&group)?;
                    revision+=1;
                    db.rows("INSERT INTO et_catalog_group(revision,definition,actor) VALUES($1::bigint,$2::jsonb,$3)",
                            &[&revision.to_string(),&json!(group).to_string(),actor])?;
                    db.rows("INSERT INTO et_bound_feature(feature) VALUES($1)",&[&id])?;
                    feature=Some(id);
                    status="created";
                    reason="verified_fact";
                }
            }
            if let Some(id)=feature.as_ref().filter(|_|member.is_none()) {
                db.rows("INSERT INTO et_feature_member(feature,proposal,witness,verified_input) VALUES($1,$2,sha256(convert_to($3,'UTF8')),$4)",&[id,proposal,key,input])?;
                member=Some(proposal.to_owned());
            }
        }
        let mut ids:BTreeSet<&str>=support.iter().map(String::as_str).collect();
        ids.insert(input);
        let mut saved=Vec::new();
        for id in ids {
            let item;
            let record=if id==input {&original} else {item=intake(db,actor,id)?; &item};
            let relation=if feature.is_none() {reason}
                else if record.witness(db,parent)?==witness {"same_verified_fact"}
                else {"support_pending"};
            if relation=="same_verified_fact" && record.proposal!=member {
                db.rows("INSERT INTO et_feature_alternate(proposal,member) VALUES($1,$2) ON CONFLICT DO NOTHING",
                        &[record.proposal.as_deref().unwrap(),member.as_deref().unwrap()])?;
            }
            db.rows("INSERT INTO et_feature_submission(parent_node,primary_input,label,supporting_input,feature,reason,member,requested_target)
                     VALUES($1,$2,$3,$4,nullif($5,''),$6,nullif($7,''),$8) ON CONFLICT(parent_node,primary_input,label,requested_target,supporting_input)
                     DO UPDATE SET feature=excluded.feature,reason=excluded.reason,member=excluded.member
                     WHERE (et_feature_submission.feature IS NULL OR excluded.feature IS NOT NULL)
                       AND (et_feature_submission.feature IS DISTINCT FROM excluded.feature
                        OR et_feature_submission.reason IS DISTINCT FROM excluded.reason)",
                    &[parent,input,label,id,feature.as_deref().unwrap_or(""),relation,member.as_deref().unwrap_or(""),target.unwrap_or("")])?;
            saved.push(json!({"input":id,"source_ref":record.source_ref,"relation":relation}));
        }
        Ok(json!({"status":status,"reason":reason,"feature":feature,"revision":revision,"sources":saved}))
    })
}

pub(super) fn cards(
    db: &mut Connection,
    feature: &str,
    current: bool,
    after: Option<&str>,
    limit: Option<u32>,
    query: &str,
) -> Result<Option<Vec<Value>>> {
    let mut versions = serde_json::Map::new();
    if current {
        let devices = db.rows(
            "SELECT DISTINCT a.decision->>'device' FROM et_feature_member b
            JOIN et_short_input i ON i.id=b.verified_input
            JOIN et_candidate_attempt a ON a.id=i.accepted_attempt
            WHERE b.feature=$1 AND a.decision->>'verification_scope'='svd_field'",
            &[feature],
        )?;
        for device in devices {
            let source = svd::active_source(db,&device)?;
            versions.insert(device, json!(source));
        }
    }
    let result=db.rows(
        "SELECT jsonb_build_object('proposal',p.body,'source_ref',o.body->>'source_ref','knowledge_state',p.knowledge_state,
          'version',p.version,'version_conflict',p.version IS NULL,'verification',a.decision,
          'verification_scope',a.decision->>'verification_scope','contributor',p.actor,'root',p.root_id,
          'classification_sources',COALESCE((SELECT jsonb_agg(t ORDER BY t.actor,t.input,t.label)
            FROM (SELECT input,source_ref,actor,label,relation FROM et_bound_sources s
                  WHERE s.member=b.proposal AND (NOT $4::boolean OR et_allowed(s.support_proposal,s.source_ref))) t),'[]'::jsonb))
         FROM et_feature_member b JOIN et_visible_proposal p ON p.id=b.proposal
         JOIN et_observation o ON o.id=p.observation
         JOIN et_short_input i ON i.id=b.verified_input
         JOIN et_candidate_attempt a ON a.id=i.accepted_attempt
         LEFT JOIN et_source_question q ON q.node=p.node
         WHERE b.feature=$1 AND p.id>$2 AND ($3='' OR strpos(lower(p.body->>'claim'),lower($3))>0
              OR strpos(lower(p.body->>'quote'),lower($3))>0)
           AND (NOT $4::boolean OR (q.node IS NULL AND p.knowledge_state='reviewed' AND p.version IS NOT NULL AND et_allowed(p.id,o.body->>'source_ref')
                AND (o.body->>'source_ref' NOT LIKE 'svd:%' OR split_part(o.body->>'source_ref','#',1)
                   = $5::jsonb->>(a.decision->>'device'))))
         ORDER BY p.id LIMIT NULLIF($6,'')::bigint", &[feature,after.unwrap_or(""),query,if current {"true"} else {"false"},
         &Value::Object(versions).to_string(),&limit.map(|n|n.to_string()).unwrap_or_default()])?;
    let mut rows = parse_rows(result)?;
    for card in rows.iter_mut().filter_map(Value::as_object_mut) {
        if let Some(items) = card.remove("classification_sources") {
            let (confirmed, pending): (Vec<_>, Vec<_>) = items
                .as_array()
                .into_iter()
                .flatten()
                .cloned()
                .partition(|item| item["relation"] == "same_verified_fact");
            card.insert("classification_sources".into(), json!(confirmed));
            if !pending.is_empty() {
                card.insert("unverified_support".into(), json!(pending));
            }
        }
    }
    Ok(Some(rows))
}
