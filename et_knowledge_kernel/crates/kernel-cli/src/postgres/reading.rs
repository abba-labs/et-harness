use super::{error, libpq::Connection, parse, parse_rows, required, short, Result};
use crate::candidate::{Candidate, Reading};
use kernel_core::Taxonomy;
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Deserialize)]
pub(super) struct Task {
    pub id: String,
    pub reader: Option<String>,
    pub reading: Option<Reading>,
}

// Always acquire the policy lock before the raw-text lock, before any input row lock.
pub(super) fn lock(db: &mut Connection, source: &str, raw: &str) -> Result<()> {
    db.rows("SELECT pg_advisory_xact_lock_shared(1481639252)", &[])?;
    db.rows("SELECT pg_advisory_xact_lock(hashtextextended(jsonb_build_array($1::text,$2::text)::text,718040))",
        &[source, raw])?;
    Ok(())
}

pub(super) fn task(db: &mut Connection, source: &str, raw: &str) -> Result<Task> {
    let params = &[source, raw];
    let found = db.rows("SELECT jsonb_build_object('id',id,'reader',reader,'reading',reading)
        FROM et_raw_reading WHERE raw_key=sha256(convert_to(jsonb_build_array($1::text,$2::text)::text,'UTF8'))
        AND source_ref=$1 AND claim=$2", params)?;
    if let Some(row) = found.first() {
        return parse(row);
    }
    let inserted = db.rows(
        "INSERT INTO et_raw_reading(source_ref,claim,raw_key)
        VALUES($1,$2,sha256(convert_to(jsonb_build_array($1::text,$2::text)::text,'UTF8')))
        RETURNING jsonb_build_object('id',id,'reader',reader,'reading',reading)",
        params,
    )?;
    required(inserted, "reading", "new")
}

pub(super) fn tasks(db: &mut Connection, actor: &str, limit: u32) -> Result<Value> {
    let rows = db.rows("SELECT jsonb_build_object('id',r.id,'source_ref',r.source_ref,'claim',r.claim)
        FROM et_raw_reading r WHERE r.reading IS NULL
        AND EXISTS (SELECT 1 FROM et_short_input i WHERE i.reading_id=r.id AND i.waiting_attempt IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM et_short_input i WHERE i.reading_id=r.id AND i.actor=$1)
        ORDER BY r.id LIMIT $2", &[actor, &limit.to_string()])?;
    Ok(json!(parse_rows(rows)?))
}

#[derive(Deserialize)]
struct Original {
    source_ref: String,
    claim: String,
}

#[derive(Deserialize)]
struct Waiting {
    actor: String,
    candidate: Candidate,
}

pub(super) fn record(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    reader: &str,
    id: &str,
    reading: &Reading,
) -> Result<Value> {
    db.transaction(|db| {
        let raw: Original = required(db.rows("SELECT jsonb_build_object('source_ref',source_ref,'claim',claim)
            FROM et_raw_reading WHERE id=$1", &[id])?, "reading task", id)?;
        if reading.basis.trim().is_empty() || !raw.claim.contains(&reading.basis) {
            return Err(error("invalid_basis", "basis must quote a continuous span of the original"));
        }
        lock(db, &raw.source_ref, &raw.claim)?;
        if !db.rows("SELECT 1 FROM et_short_input WHERE reading_id=$1 AND actor=$2 LIMIT 1", &[id,reader])?.is_empty() {
            return Err(error("self_reading", "author and independent reader must differ"));
        }
        let saved = db.rows("SELECT reading FROM et_raw_reading WHERE id=$1 AND reading IS NOT NULL", &[id])?;
        if let Some(saved) = saved.first() {
            if parse::<Value>(saved)? == json!(reading) {
                return Ok(json!({"receipt":"already_present"}));
            }
            return Err(error("reading_conflict", "this raw reading has already been recorded"));
        }
        let rows = db.rows("SELECT jsonb_build_object('actor',i.actor,'candidate',a.candidate)
            FROM et_short_input i JOIN et_candidate_attempt a ON a.id=i.waiting_attempt
            WHERE i.reading_id=$1 ORDER BY i.id", &[id])?;
        if rows.is_empty() {
            return Err(error("inactive_task", "no contribution is waiting for this reading"));
        }
        db.rows("UPDATE et_raw_reading SET reading=$2::jsonb,reader=$3,completed_at=clock_timestamp() WHERE id=$1",
            &[id,&json!(reading).to_string(),reader])?;
        for row in &rows {
            let waiting: Waiting = parse(row)?;
            short::apply(db,taxonomy,&waiting.actor,&raw.source_ref,&raw.claim,short::Submission::Text(Some(&waiting.candidate)))?;
        }
        Ok(json!({"receipt":"recorded","processed":rows.len()}))
    })
}
