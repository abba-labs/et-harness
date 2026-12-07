use super::{error, libpq::Connection, parse, parse_rows, source_rank, Result};
use crate::GovernanceChange;
use serde_json::{json, Value};
use std::collections::BTreeSet;

// Match materialized evidence or canonical policy locators. Aliases are only entry hints.
pub(super) fn affected(db: &mut Connection, kind: &str, key: &str) -> Result<Vec<String>> {
    if kind == "proposal" {
        return db.rows("SELECT node FROM et_proposal WHERE id=$1", &[key]);
    }
    let (observation, evidence, pin, dependency) = if kind == "edition" {
        ("et_edition(o.body->>'source_ref')", "et_edition(e.source_ref)", "et_edition(loc.locator)", "'sha256:'||lower(dep.digest)")
    } else {
        ("(o.body->>'source_ref')", "e.source_ref", "loc.locator","dep.ref")
    };
    // All fragments above are fixed SQL. The locator is always a bound parameter.
    db.rows(&format!("SELECT p.node FROM et_observation o JOIN et_proposal p ON p.observation=o.id
        WHERE {observation}=$1 UNION SELECT p.node FROM et_feature_evidence e JOIN et_proposal p ON p.id=e.proposal
        WHERE {evidence}=$1
        UNION SELECT p.node FROM et_code_call_site e JOIN et_proposal p ON p.id=e.proposal WHERE {evidence}=$1
        UNION SELECT p.node FROM et_code_macro_use e JOIN et_proposal p ON p.id=e.proposal WHERE {evidence}=$1
        UNION SELECT p.node FROM et_manual_example_context e JOIN et_proposal p ON p.id=e.proposal WHERE {evidence}=$1
        UNION SELECT p.node FROM et_review r JOIN et_proposal p ON p.id=r.chosen
        CROSS JOIN LATERAL jsonb_each_text(r.body#>'{{verification,evidence_versions}}') dep(ref,digest)
        WHERE r.body#>'{{verification,evidence_versions}}' IS NOT NULL AND ({dependency})=$1
        UNION SELECT loc.node FROM et_short_route loc JOIN et_source_question q USING(node)
        WHERE {pin}=$1 AND loc.locator=(q.policy->'sources'->loc.pin_index->>'source_ref') ORDER BY 1"), &[key])
}

pub(super) fn apply(db: &mut Connection, actor: &str, id: &str, expected: u64,
                    reason: &str, changes: &[GovernanceChange]) -> Result<Value> {
    if id.trim().is_empty() || reason.trim().is_empty() || changes.is_empty() {
        return Err(error("invalid_input","a governance change needs an ID, reason and targets"));
    }
    let mut keys = BTreeSet::new();
    for change in changes {
        let valid = match change.kind.as_str() {
            "source" | "proposal" => !change.target.trim().is_empty(),
            "edition" => change.target.strip_prefix("sha256:").is_some_and(|d|
                d.len()==64 && d.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))),
            _ => false,
        };
        if !valid || !keys.insert((&change.kind,&change.target)) {
            return Err(error("invalid_input","unknown, repeated or malformed governance target"));
        }
    }
    let request = json!({"expected_revision":expected,"reason":reason,"changes":changes}).to_string();
    db.transaction(|db| {
        // Contributions and policy edits take the same lock before changing a ranked answer.
        db.rows("SELECT pg_advisory_xact_lock(1481639252)", &[])?;
        let saved = db.rows("SELECT jsonb_build_object('matches',actor=$2 AND request=$3::jsonb,
            'revision',revision,'affected_nodes',affected_nodes) FROM et_governance_event WHERE id=$1",
            &[id,actor,&request])?;
        if let Some(row) = saved.first() {
            let value: Value = parse(row)?;
            if value["matches"] != true { return Err(error("id_conflict","governance ID already in use")); }
            return Ok(json!({"receipt":"already_present","revision":value["revision"],"affected_nodes":value["affected_nodes"]}));
        }
        let current: u64 = parse(&db.rows("SELECT coalesce(max(revision),0) FROM et_governance_event",&[])?[0])?;
        if expected != current { return Err(error("version_conflict","governance revision changed")); }
        let mut nodes = BTreeSet::new();
        for change in changes {
            let blocked = !db.rows("SELECT 1 FROM et_withdrawn WHERE kind=$1 AND target=$2",
                &[&change.kind,&change.target])?.is_empty();
            let scoped = affected(db,&change.kind,&change.target)?;
            if !blocked && scoped.is_empty() { return Err(error("not_found","no registered or contributed target")); }
            if change.withdrawn == blocked { return Err(error("unchanged_governance","target already in requested state")); }
            nodes.extend(scoped);
        }
        let revision = (current+1).to_string();
        db.rows("INSERT INTO et_governance_event(revision,id,actor,request,affected_nodes)
            VALUES($1::bigint,$2,$3,$4::jsonb,ARRAY(SELECT jsonb_array_elements_text($5::jsonb)))",
            &[&revision,id,actor,&request,&json!(nodes).to_string()])?;
        for change in changes {
            if change.withdrawn {
                db.rows("INSERT INTO et_withdrawn(kind,target,revision) VALUES($1,$2,$3::bigint)",
                    &[&change.kind,&change.target,&revision])?;
            } else {
                db.rows("DELETE FROM et_withdrawn WHERE kind=$1 AND target=$2", &[&change.kind,&change.target])?;
            }
        }
        for node in &nodes {
            source_rank::refresh_governance(db,node,actor,&revision)?;
        }
        Ok(json!({"receipt":"applied","revision":current+1,"affected_nodes":nodes}))
    })
}

pub(super) fn history(db: &mut Connection, node: Option<&str>, after: u64, limit: u32) -> Result<Value> {
    let rows = db.rows("SELECT to_jsonb(e) FROM et_governance_event e WHERE revision>$1::bigint
        AND ($2='' OR affected_nodes @> ARRAY[$2]) ORDER BY revision LIMIT $3::bigint",
        &[&after.to_string(),node.unwrap_or(""),&limit.to_string()])?;
    Ok(json!(parse_rows(rows)?))
}

