use super::{error, libpq::Connection, parse, review, Result};
use crate::Decision;
use kernel_core::Taxonomy;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeSet,
    io::Write,
    path::Path,
    process::{Command, Stdio},
};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Pin {
    source_path: String,
    source_ref: String,
    sha256: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Rule {
    id: String,
    pub root: String,
    pub node: String,
    source_path: String,
    source_ref: String,
    sha256: String,
    function: String,
    parameter_type: String,
    parameter: String,
    field: String,
    claim_forms: Vec<String>,
    #[serde(default)]
    supporting_sources: Vec<Pin>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Policy {
    database: String,
    rules: Vec<Rule>,
}

fn valid_identifier(s: &str) -> bool {
    s.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && s.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_')
}

fn valid_pin(path: &str, reference: &str, digest: &str) -> bool {
    Path::new(path).is_absolute()
        && !reference.trim().is_empty()
        && digest.len() == 64
        && digest.bytes().all(|c| c.is_ascii_hexdigit())
}

pub(super) fn load(db: &mut Connection, taxonomy: &Taxonomy) -> Result<Vec<Rule>> {
    let Some(path) = std::env::var_os("ET_KERNEL_AUTO_POLICY") else {
        return Ok(vec![]);
    };
    let file = std::fs::File::open(path).map_err(|e| error("invalid_policy", e.to_string()))?;
    let policy: Policy =
        serde_json::from_reader(file).map_err(|e| error("invalid_policy", e.to_string()))?;
    if db.rows("SELECT current_database()", &[])?[0] != policy.database {
        return Err(error(
            "invalid_policy",
            "policy is bound to a different database",
        ));
    }
    let mut roots = BTreeSet::new();
    let mut names = BTreeSet::new();
    for rule in &policy.rules {
        taxonomy.get(&rule.node)?;
        let mut refs = BTreeSet::from([&rule.source_ref]);
        if rule.id.trim().is_empty()
            || rule.root.trim().is_empty()
            || !roots.insert(&rule.root)
            || !names.insert(&rule.id)
            || !valid_pin(&rule.source_path, &rule.source_ref, &rule.sha256)
            || !rule.supporting_sources.iter().all(|p| {
                valid_pin(&p.source_path, &p.source_ref, &p.sha256) && refs.insert(&p.source_ref)
            })
            || ![
                &rule.function,
                &rule.parameter_type,
                &rule.parameter,
                &rule.field,
            ]
            .iter()
            .all(|s| valid_identifier(s))
            || rule.claim_forms.is_empty()
            || !rule.claim_forms.iter().all(|s| {
                s.matches("{value}").count() == 1 && !s.replace("{value}", "").trim().is_empty()
            })
        {
            return Err(error(
                "invalid_policy",
                "invalid or duplicate source-default rule",
            ));
        }
    }
    Ok(policy.rules)
}

fn verify(rule: &Rule, candidates: Vec<Value>) -> Option<Value> {
    // Isolated standard library helper reads bounded, host-configured files. It never loads or runs SDK code.
    let mut child = Command::new("/usr/bin/python3")
        .args(["-I", "-B", "-c", include_str!("verify_default.py")])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let input = serde_json::to_vec(&json!({"rule":rule,"candidates":candidates})).ok()?;
    let sent = child.stdin.take()?.write_all(&input);
    let output = child.wait_with_output().ok()?;
    if sent.is_err() || !output.status.success() {
        return None;
    }
    serde_json::from_slice(&output.stdout).ok()
}

/// Caller owns a transaction. Serialize the evidence snapshot and its decision with manual reviews and writers.
pub(super) fn evaluate(db: &mut Connection, rule: &Rule) -> Result<Value> {
    if db
        .rows(
            "SELECT id FROM et_proposal WHERE id=$1 AND root_id=id AND node=$2 FOR UPDATE",
            &[&rule.root, &rule.node],
        )?
        .is_empty()
    {
        return Ok(json!({"status":"not_applicable","reason":"root_not_found"}));
    }
    let rows = db.rows("SELECT CASE WHEN octet_length(p.body::text)+octet_length(o.body::text)>32768 THEN 'null'::jsonb
        ELSE jsonb_build_object('id',p.id,'claim',p.body->>'claim','quote',p.body->>'quote',
                                'source_ref',o.body->>'source_ref','text',o.body->>'text') END
        FROM et_visible_proposal p JOIN et_observation o ON o.id=p.observation
        WHERE p.root_id=$1 AND p.knowledge_state='contested' ORDER BY p.id LIMIT 65", &[&rule.root])?;
    if rows.is_empty() {
        return Ok(json!({"status":"not_applicable","reason":"not_contested"}));
    }
    if rows.len() > 64 || rows.iter().any(|s| s == "null") {
        return Ok(json!({"status":"pending","reason":"verification_size_limit"}));
    }
    let candidates = rows
        .iter()
        .map(|s| parse(s))
        .collect::<Result<Vec<Value>>>()?;
    let Some(verdict) = verify(rule, candidates) else {
        return Ok(json!({"status":"pending","reason":"verifier_unavailable"}));
    };
    if verdict["status"] != "verified" {
        return Ok(verdict);
    }
    let chosen = verdict["chosen"]
        .as_str()
        .ok_or_else(|| error("verifier_error", "missing candidate"))?;
    let (count,generation,receipt): (u64,u64,String) = parse(&db.rows("SELECT jsonb_build_array(count(*),
        coalesce((SELECT max(generation) FROM et_review WHERE root_id=$1),0),gen_random_uuid()::text) FROM et_proposal WHERE root_id=$1",
        &[&rule.root])?[0])?;
    let decision = Decision {
        id: format!("kernel:auto:{receipt}"),
        target: rule.root.clone(),
        chosen: chosen.into(),
        expected_count: count,
        expected_review: generation,
        reason: format!(
            "固定版本源码中的 {} 对 {} 的直接赋值与候选原句和值一致。",
            rule.function, rule.field
        ),
    };
    review::record_in_transaction(
        db,
        "kernel/source-default",
        &decision,
        Some(&verdict["proof"]),
    )?;
    Ok(
        json!({"status":"adopted","decision":decision.id,"chosen":chosen,"verification":verdict["proof"]}),
    )
}
