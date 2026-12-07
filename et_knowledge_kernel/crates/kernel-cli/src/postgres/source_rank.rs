use super::{error, libpq::Connection, parse, Result};
use super::short::Intake;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct SourceRecord {
    pub(super) source_ref: String,
    pub(super) quote: String,
    pub(super) value: String,
    category: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(super) intake: Option<Intake>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct SourcePolicy {
    levels: BTreeMap<String, u8>,
    sources: Vec<SourceRecord>,
    #[serde(default,skip_serializing_if="Option::is_none")]
    finding_scope: Option<super::findings::Scope>,
}

// Prevent a policy install/backfill from racing a contribution to the same question.
pub(super) fn lock_writer(db: &mut Connection, node: &str) -> Result<()> {
    db.rows(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended($1,718039))",
        &[node],
    )?;
    Ok(())
}

pub(super) fn current(db: &mut Connection, node: &str) -> Result<Option<Value>> {
    db.rows(
        "SELECT answer FROM et_source_question WHERE node=et_effective_question($1)",
        &[node],
    )?
    .first()
    .map(|row| parse(row))
    .transpose()
}

pub(super) fn configure(
    db: &mut Connection,
    taxonomy: &kernel_core::Taxonomy,
    node: &str,
    expected: u64,
    policy: &SourcePolicy,
    actor: &str,
) -> Result<Value> {
    let mut pins = BTreeSet::new();
    if let Some(scope) = &policy.finding_scope {
        scope.validate()?;
        scope.check_owner(taxonomy,node)?;
    }
    if policy.sources.iter().any(|p| p.intake.as_ref().is_some_and(|i| !i.valid(&p.quote))) {
        return Err(error("invalid_policy", "invalid intake aliases, forms or register evidence"));
    }
    if policy.levels.is_empty()
        || policy
            .levels
            .iter()
            .any(|(k, v)| k.trim().is_empty() || !(1..=3).contains(v))
        || policy.sources.iter().any(|p| {
            [&p.source_ref, &p.quote, &p.value]
                .iter()
                .any(|s| s.trim().is_empty())
                || !policy.levels.contains_key(&p.category)
                || !pins.insert((&p.source_ref, &p.quote))
        })
    {
        return Err(error(
            "invalid_policy",
            "expected levels 1–3 and unique scoped source excerpts with values",
        ));
    }
    let body = json!(policy);
    db.transaction(|db| {
        // A lookup and the registration it uses must see the same set of source aliases.
        db.rows("SELECT pg_advisory_xact_lock(1481639252)", &[])?;
        db.rows("SELECT pg_advisory_xact_lock(hashtextextended($1,718039))",&[node])?;
        let rows = db.rows("SELECT jsonb_build_object('version',version,'policy',policy) FROM et_source_question WHERE node=$1",&[node])?;
        let existing: Value = rows.first().map(|r| parse(r)).transpose()?.unwrap_or(Value::Null);
        let version = existing["version"].as_u64().unwrap_or(0);
        if existing["policy"] == body {
            return Ok(json!({"receipt":"already_present","version":version}));
        }
        if expected != version {
            return Err(error("version_conflict","source policy changed"));
        }
        if existing["policy"]["finding_scope"] != body["finding_scope"] &&
            !db.rows("SELECT 1 FROM et_field_finding WHERE node=$1 LIMIT 1", &[node])?.is_empty() {
            return Err(error("scope_conflict","a question holding original findings cannot change its scope"));
        }
        let old_owner=db.rows("SELECT et_effective_question($1)", &[node])?;
        db.rows("INSERT INTO et_source_question(node,version,policy) VALUES($1,1,$2::jsonb)
            ON CONFLICT(node) DO UPDATE SET version=et_source_question.version+1,policy=excluded.policy",
            &[node,&body.to_string()])?;
        db.rows("DELETE FROM et_short_route WHERE node=$1", &[node])?;
        db.rows("INSERT INTO et_short_route SELECT * FROM et_registered_locations WHERE node=$1", &[node])?;
        refresh(db,node,actor,None)?;
        if existing["policy"]["finding_scope"] != body["finding_scope"] && old_owner[0]!=node {
            refresh(db,&old_owner[0],actor,None)?;
        }
        Ok(json!({"receipt":"configured","version":version+1}))
    })
}

pub(super) fn refresh(
    db: &mut Connection,
    node: &str,
    actor: &str,
    proposal: Option<&str>,
) -> Result<Option<Value>> {
    refresh_for(db, node, actor, proposal, None, None)
}

pub(super) fn refresh_governance(db: &mut Connection, node: &str, actor: &str, revision: &str) -> Result<Option<Value>> {
    refresh_for(db, node, actor, None, Some(revision), None)
}

pub(super) fn refresh_publication(db: &mut Connection, node: &str, actor: &str, id: &str) -> Result<Option<Value>> {
    refresh_for(db, node, actor, None, None, Some(id))
}

fn refresh_for(db: &mut Connection, node: &str, actor: &str, proposal: Option<&str>,
               governance: Option<&str>, publication: Option<&str>) -> Result<Option<Value>> {
    let result=refresh_one(db,node,actor,proposal,governance,publication)?;
    if result.is_none() {
        return Ok(result);
    }
    let effective=db.rows("SELECT et_effective_question($1)", &[node])?;
    if effective[0]!=node {
        return refresh_one(db,&effective[0],actor,proposal,governance,publication);
    }
    Ok(result)
}

fn refresh_one(db: &mut Connection, node: &str, actor: &str, proposal: Option<&str>,
               governance: Option<&str>, publication: Option<&str>) -> Result<Option<Value>> {
    // After the row lock the next SQL statement gets a new READ COMMITTED snapshot.
    let prev = db.rows(
        "SELECT answer FROM et_source_question WHERE node=$1 FOR UPDATE",
        &[node],
    )?;
    let Some(previous) = prev.first() else {
        return Ok(None);
    };
    let rows = db.rows(include_str!("source-answer.sql"), &[node])?;
    let next = &rows[0];
    if next != previous {
        db.rows(
            "WITH updated AS (
             UPDATE et_source_question SET answer=$2::jsonb WHERE node=$1 RETURNING policy
           ) INSERT INTO et_source_event(node,actor,proposal,policy_snapshot,answer,governance_revision,svd_publication)
             SELECT $1,$3,NULLIF($4,''),CASE WHEN $4='' AND $5='' AND $6='' THEN policy END,$2::jsonb,
                    NULLIF($5,'')::bigint,NULLIF($6,'') FROM updated",
            &[node, next, actor, proposal.unwrap_or(""),governance.unwrap_or(""),publication.unwrap_or("")],
        )?;
    }
    Ok(Some(parse(next)?))
}
