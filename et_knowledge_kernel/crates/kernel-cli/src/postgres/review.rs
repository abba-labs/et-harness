use super::{error, libpq::Connection, parse, Result};
use crate::Decision;
use serde_json::{json, Value};

fn replay(db: &mut Connection, id: &str, actor: &str, body: &str) -> Result<Option<Value>> {
    let rows = db.rows(
        "SELECT jsonb_build_object('matches',actor=$2 AND body=$3::jsonb,'generation',generation)
        FROM et_review WHERE id=$1",
        &[id, actor, body],
    )?;
    let Some(row) = rows.first() else {
        return Ok(None);
    };
    let saved: Value = parse(row)?;
    if saved["matches"] != true {
        return Err(error("id_conflict", "decision ID already in use"));
    }
    Ok(Some(
        json!({"receipt":"already_present","review_version":saved["generation"]}),
    ))
}

pub(super) fn record(db: &mut Connection, actor: &str, d: &Decision) -> Result<Value> {
    db.transaction(|db| {
        let nodes = db.rows(
            "SELECT node FROM et_proposal WHERE id=$1 AND root_id=id",
            &[&d.target],
        )?;
        if let Some(node) = nodes.first() {
            super::source_rank::lock_writer(db, node)?;
        }
        record_in_transaction(db, actor, d, None)
    })
}

pub(super) fn record_in_transaction(
    db: &mut Connection,
    actor: &str,
    d: &Decision,
    proof: Option<&Value>,
) -> Result<Value> {
    if d.id.trim().is_empty() || d.reason.trim().is_empty() {
        return Err(error(
            "invalid_input",
            "a decision needs a stable ID and a reason",
        ));
    }
    let mut record = json!(d);
    if let Some(proof) = proof {
        record["verification"] = proof.clone();
    }
    let body = record.to_string();
    // Revision writers use this same lock. Count includes stale, unversioned contributions.
    let root = db.rows(
        "SELECT node FROM et_proposal WHERE id=$1 AND root_id=id FOR UPDATE",
        &[&d.target],
    )?;
    if root.is_empty() {
        return Err(error("not_found", "unknown revision root"));
    }
    if let Some(saved) = replay(db, &d.id, actor, &body)? {
        return Ok(saved);
    }
    if super::source_rank::current(db, &root[0])?.is_some() {
        return Err(error(
            "source_policy_active",
            "use the source policy of this scoped question",
        ));
    }
    let rows = db.rows(
        "SELECT jsonb_build_object('count',count(*),
             'review',coalesce((SELECT max(generation) FROM et_review WHERE root_id=$1),0),
             'member',bool_or(id=$2)) FROM et_proposal WHERE root_id=$1",
        &[&d.target, &d.chosen],
    )?;
    let state: Value = parse(&rows[0])?;
    if state["count"] != d.expected_count || state["review"] != d.expected_review {
        return Err(error(
            "stale_review",
            "contributions or decisions changed; read history again",
        ));
    }
    if state["member"] != true {
        return Err(error(
            "invalid_input",
            "chosen proposal must belong to this root",
        ));
    }
    let generation = d.expected_review + 1;
    let inserted = db.rows("INSERT INTO et_review(id,root_id,chosen,generation,considered,actor,body)
            SELECT $1,$2,$3,$4::bigint,array_agg(id ORDER BY id),$5,$6::jsonb FROM et_proposal WHERE root_id=$2
            ON CONFLICT(id) DO NOTHING RETURNING id",
            &[&d.id,&d.target,&d.chosen,&generation.to_string(),actor,&body])?;
    if inserted.is_empty() {
        return replay(db, &d.id, actor, &body)?
            .ok_or_else(|| error("database_error", "missing decision receipt"));
    }
    Ok(json!({"receipt":"created","review_version":generation}))
}
