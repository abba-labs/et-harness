use super::{error, libpq::Connection, manual_rows, observe, parse, reading, review, source_rank, submit, Result};
use crate::candidate::{Action, Candidate, RegisteredFact};
use kernel_core::{Observation, Proposal, Taxonomy};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeSet;

/// A form is a sequence of slots. Each slot consumes one complete literal alternative.
/// A host may include the empty alternative for an optional slot.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Intake {
    #[serde(default)]
    aliases: Vec<String>,
    #[serde(default)]
    forms: Vec<Vec<Vec<String>>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    register: Option<RegisteredFact>,
}

fn phrase(s: &str) -> String {
    let mut out = String::new();
    let mut spaced = false;
    for ch in s.trim().chars() {
        if ch.is_whitespace() {
            spaced = true;
        } else {
            let identifier = |c: char| c.is_ascii_alphanumeric() || c == '_';
            if spaced && identifier(ch) && out.ends_with(identifier) {
                out.push(' ');
            }
            out.push(match ch {
                '，' => ',',
                '；' => ';',
                _ => ch,
            });
            spaced = false;
        }
    }
    out
}

impl Intake {
    pub(super) fn valid(&self, quote: &str) -> bool {
        self.aliases.iter().all(|a| !a.trim().is_empty())
            && self.register.as_ref().is_none_or(|r| r.valid(quote))
            && self.forms.iter().all(|slots| {
                slots.iter().all(|s| !s.is_empty())
                    && slots.iter().any(|s| s.iter().all(|a| !a.trim().is_empty()))
            })
    }

    fn accepts(&self, sentence: &str) -> bool {
        let text = phrase(sentence);
        let text = text.strip_suffix('。').unwrap_or(&text);
        self.forms.iter().any(|slots| {
            let mut offsets = BTreeSet::from([0]);
            for choices in slots {
                let mut next = BTreeSet::new();
                for choice in choices {
                    let literal = phrase(choice);
                    for &at in &offsets {
                        if text[at..].starts_with(&literal) {
                            next.insert(at + literal.len());
                        }
                    }
                }
                if next.is_empty() {
                    return false;
                }
                offsets = next;
            }
            offsets.contains(&text.len())
        })
    }
}

#[derive(Deserialize)]
struct Binding {
    node: String,
    version: u64,
    pin: source_rank::SourceRecord,
}

impl Binding {
    fn matches_text(&self, claim: &str) -> bool {
        claim.trim() == self.pin.value || self.pin.intake.as_ref().is_some_and(|i| i.accepts(claim))
    }

    fn registered(&self) -> Option<&RegisteredFact> {
        self.pin.intake.as_ref()?.register.as_ref()
    }

    fn material(&self) -> Material<'_> {
        Material { node: &self.node, source_ref: &self.pin.source_ref, quote: &self.pin.quote, claim: &self.pin.value }
    }
}

struct Material<'a> {
    node: &'a str,
    source_ref: &'a str,
    quote: &'a str,
    claim: &'a str,
}

impl Material<'_> {
    fn key(&self) -> String {
        json!([self.node, self.source_ref, self.quote, self.claim]).to_string()
    }
}

#[derive(Clone, Copy)]
pub(super) enum Submission<'a> {
    Text(Option<&'a Candidate>),
    Fact(&'a manual_rows::Rows),
}

struct FactLine<'a> {
    subject: &'a str,
    action: Action,
    value: u64,
    effect: &'a str,
    conditions: BTreeSet<&'a str>,
}

impl<'a> FactLine<'a> {
    fn parse(line: &'a str) -> Option<Self> {
        let mut fields = line.split('|').map(str::trim);
        let subject = fields.next().filter(|s| !s.is_empty())?;
        let mut operation = fields.next()?.split_whitespace();
        let action = match operation.next()? {
            "读回" => Action::Read,
            "写入" => Action::Write,
            _ => return None,
        };
        let value = operation.next()?.parse().ok()?;
        if operation.next().is_some() {
            return None;
        }
        let effect = fields.next().filter(|s| !s.is_empty())?;
        let mut conditions = BTreeSet::new();
        for field in fields {
            let condition = field.strip_prefix("条件=")?.trim();
            if condition.is_empty() {
                return None;
            }
            conditions.insert(condition);
        }
        Some(Self {
            subject,
            action,
            value,
            effect,
            conditions,
        })
    }

    fn matches(&self, record: &RegisteredFact) -> bool {
        let fact = &record.fact;
        self.subject == fact.subject
            && self.action == fact.action
            && self.value == fact.value
            && (self.effect == fact.effect || record.effect_label.as_deref() == Some(self.effect))
            && self.conditions.iter().copied()
                .eq(fact.conditions.iter().map(String::as_str))
    }
}

fn resolve<'a>(
    bindings: &'a [Binding],
    claim: &str,
    kind: Submission<'_>,
) -> std::result::Result<&'a Binding, &'static str> {
    let Some(first) = bindings.first() else {
        return Err("unknown_location");
    };
    if bindings
        .iter()
        .any(|b| b.pin.source_ref != first.pin.source_ref)
    {
        return Err("ambiguous_location");
    }
    let candidate = match kind {
        Submission::Fact(_) => {
            let line = FactLine::parse(claim).ok_or("invalid_fact_format")?;
            let mut matches = bindings.iter()
                .filter(|b| b.registered().is_some_and(|r| line.matches(r)));
            let binding = matches.next().ok_or("unmatched_fact")?;
            return if matches.next().is_none() {
                Ok(binding)
            } else {
                Err("ambiguous_claim")
            };
        }
        Submission::Text(candidate) => candidate,
    };
    let fact = candidate.map(|c| c.grounded_fact(claim)).transpose()?;
    let mut matches = bindings.iter().filter(|b| match fact {
        Some(f) => b.registered().is_some_and(|r| &r.fact == f),
        None => b.matches_text(claim),
    });
    let matched = matches.next().ok_or(if fact.is_some() {
        "unmatched_candidate"
    } else {
        "unmatched_claim"
    })?;
    if matches.next().is_some() {
        return Err("ambiguous_claim");
    }
    if fact.is_some()
        && bindings
            .iter()
            .any(|b| !std::ptr::eq(b, matched) && b.matches_text(claim))
    {
        return Err("known_raw_conflict");
    }
    Ok(matched)
}

/// Only the first contribution to this scoped, versioned source fact materializes evidence.
/// The unique key also serializes concurrent first contributions from different actors.
fn link_fact(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    input: &str,
    material: &Material<'_>,
    key: &str,
) -> Result<(String, bool)> {
    let new = db.rows(
        "INSERT INTO et_short_fact(fact_key,first_input) VALUES(sha256(convert_to($1,'UTF8')),$2)
         ON CONFLICT(fact_key) DO NOTHING RETURNING proposal_id",
        &[key, input],
    )?;
    if let Some(proposal_id) = new.into_iter().next() {
        // Only legacy, source-keyed entries may adopt an earlier unclassified proposal.
        let existing = if key==material.key() { db.rows(
            "SELECT p.id FROM et_proposal p JOIN et_observation o ON o.id=p.observation
             WHERE p.node=$1 AND p.body->>'claim'=$2 AND p.body->>'quote'=$3 AND o.body->>'source_ref'=$4
             ORDER BY p.id LIMIT 1",
            &[material.node, material.claim, material.quote, material.source_ref],
        )? } else { Vec::new() };
        if let Some(id) = existing.into_iter().next() {
            db.rows(
                "UPDATE et_short_fact SET proposal_id=$2 WHERE proposal_id=$1",
                &[&proposal_id, &id],
            )?;
            return Ok((id, false));
        }
        let item = Observation {
            id: format!("o-{proposal_id}"),
            source_ref: material.source_ref.into(),
            text: material.quote.into(),
            scope: Some(material.node.into()),
            source_context: None,
        };
        observe(db, taxonomy, actor, &item)?;
        let proposal = Proposal {
            id: proposal_id.clone(),
            observation: item.id,
            node: material.node.into(),
            claim: material.claim.into(),
            quote: material.quote.into(),
            link: None,
        };
        submit(db, taxonomy, actor, &proposal, None)?;
        source_rank::refresh(db, material.node, actor, Some(&proposal_id))?;
        Ok((proposal_id, true))
    } else {
        let ids = db.rows(
            "SELECT proposal_id FROM et_short_fact WHERE fact_key=sha256(convert_to($1,'UTF8'))",
            &[key],
        )?;
        Ok((
            ids.into_iter()
                .next()
                .ok_or_else(|| error("database_error", "missing source fact"))?,
            false,
        ))
    }
}

#[derive(Deserialize)]
struct Input {
    id: String,
    proposal: Option<String>,
    accepted: Option<Value>,
    scope: Option<String>,
    waiting: Option<String>,
}

fn reserve_input(
    db: &mut Connection,
    actor: &str,
    locator: &str,
    claim: &str,
    kind: Submission<'_>,
) -> Result<Input> {
    let key = match kind {
        Submission::Fact(_) => json!(["fact", actor, locator, claim]),
        Submission::Text(_) => json!([actor, locator, claim]),
    }.to_string();
    let params = [&*key, actor, locator, claim];
    let new = db.rows(
        "INSERT INTO et_short_input(id,actor,source_ref,claim)
         VALUES(encode(sha256(convert_to($1,'UTF8')),'hex'),$2,$3,$4)
         ON CONFLICT(id) DO NOTHING RETURNING id",
        &params,
    )?;
    if let Some(id) = new.into_iter().next() {
        return Ok(Input {
            id,
            proposal: None,
            accepted: None,
            scope: None,
            waiting: None,
        });
    }
    let rows = db.rows(
        "SELECT jsonb_build_object('id',i.id,'proposal',i.proposal,'accepted',a.candidate,
            'scope',a.decision->>'verification_scope','waiting',i.waiting_attempt::text)
         FROM et_short_input i LEFT JOIN et_candidate_attempt a ON a.id=i.accepted_attempt
         WHERE i.id=encode(sha256(convert_to($1,'UTF8')),'hex') AND i.actor=$2
         AND i.source_ref=$3 AND i.claim=$4 FOR UPDATE OF i",
        &params,
    )?;
    super::required(rows, "contribution", &key)
}

// Keep revisions of an interpretation and its verdict; an identical replay adds no audit event.
fn log_attempt(
    db: &mut Connection,
    id: &str,
    candidate: &Value,
    decision: &Value,
) -> Result<String> {
    let payload = candidate.to_string();
    let verdict = decision.to_string();
    let key = json!([candidate, decision]).to_string();
    let rows = db.rows(
        "INSERT INTO et_candidate_attempt(input_id,candidate,decision,digest)
         VALUES($1,$2::jsonb,$3::jsonb,sha256(convert_to($4,'UTF8')))
         ON CONFLICT(input_id,digest) DO NOTHING RETURNING id",
        &[id, &payload, &verdict, &key],
    )?;
    if let Some(attempt) = rows.into_iter().next() {
        return Ok(attempt);
    }
    db.rows(
        "SELECT id FROM et_candidate_attempt WHERE input_id=$1 AND digest=sha256(convert_to($2,'UTF8'))",
        &[id, &key],
    )?
    .into_iter()
    .next()
    .ok_or_else(|| error("database_error", "missing candidate attempt"))
}

fn defer(
    db: &mut Connection,
    input: &Input,
    candidate: Option<&Value>,
    reason: &str,
) -> Result<Value> {
    let mut result = if let Some(existing) = &input.proposal {
        json!({"id":input.id,"status":"candidate_rejected","existing_proposal":existing,"reason":reason})
    } else {
        db.rows(
            "UPDATE et_short_input SET reason=$2,waiting_attempt=NULL WHERE id=$1
             AND (reason IS DISTINCT FROM $2 OR waiting_attempt IS NOT NULL)",
            &[&input.id, reason],
        )?;
        json!({"id":input.id,"status":"pending","reason":reason})
    };
    if let Some(c) = candidate {
        result["attempt_id"] = json!(log_attempt(db, &input.id, c, &result)?);
    }
    Ok(result)
}

fn from_manual(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    input: &Input,
    locator: &str,
    claim: &str,
    row: &manual_rows::Row,
) -> Result<Value> {
    let payload = json!({"fact_line":claim});
    let Some(line) = FactLine::parse(claim) else {
        return defer(db, input, Some(&payload), "invalid_fact_format");
    };
    let Some(effect) = row.effect(line.action, line.value) else {
        return defer(db, input, Some(&payload), "unverified_manual_entry");
    };
    if line.subject != row.subject || !line.conditions.is_empty()
        || line.effect.strip_suffix('.').unwrap_or(line.effect) != effect {
        return defer(db, input, Some(&payload), "unverified_manual_entry");
    }
    let action=if line.action==Action::Read {"read"} else {"write"};
    if let Some((node,group))=taxonomy.feature_for(&row.subject,action) {
        let field=&node.register_feature.as_ref().unwrap().field;
        if !field.split_once('.').is_some_and(|(r,f)|r==f) {
            return defer(db,input,Some(&payload),"unverified_manual_field");
        }
        return grouped_entry(db,taxonomy,actor,input,locator,claim,row,&line,node,group,None);
    }
    taxonomy.get(&row.scope)?;
    if source_rank::current(db, &row.scope)?.is_some() {
        return defer(db, input, Some(&payload), "source_policy_active");
    }
    let operation = match line.action { Action::Write => "写入", Action::Read => "读回" };
    let canonical = format!("{} | {operation} {} | {effect}", row.subject, line.value);
    let material = Material { node: &row.scope, source_ref: locator, quote: &row.text, claim: &canonical };
    let proof = json!({"verification_scope":"manual_table_entry","source_ref":locator,
        "evidence":row.text,"subject":row.subject,"action":line.action,"value":line.value,"effect":effect});
    publish_verified(db, taxonomy, actor, input, &payload, &material, &proof,
        "manual-row", "对象、动作、数值及完整作用与固定版本手册的同一表项一致。")
}

fn publish_verified(db: &mut Connection, taxonomy: &Taxonomy, actor: &str, input: &Input,
    payload: &Value, material: &Material<'_>, proof: &Value, verifier: &str, reason: &str) -> Result<Value> {
    let key=if proof.get("group").is_some() {
        json!(["group_feature_v1",material.node,proof["action"],proof["value"],proof["effect"]]).to_string()
    } else if verifier == "manual-passage" {
        // The display title can change independently of the versioned source.
        json!(["manual_passage_v1",material.node,material.source_ref,material.quote]).to_string()
    } else { material.key() };
    let (id, created) = link_fact(db, taxonomy, actor, &input.id, material,&key)?;
    if created {
        let decision = crate::Decision {
            id: format!("kernel:{verifier}:{id}"), target: id.clone(), chosen: id.clone(),
            expected_count: 1, expected_review: 0, reason: reason.into(),
        };
        review::record_in_transaction(db, &format!("kernel/{verifier}"), &decision, Some(proof))?;
    }
    if let Some(group)=proof["group"].as_str() {
        let existing=db.rows("SELECT 1 FROM et_feature_evidence WHERE proposal=$1 AND group_name=$2 AND source_ref=$3",
            &[&id,group,material.source_ref])?;
        if existing.is_empty() {
            let observation=if created {format!("o-{id}")} else {
                let oid=format!("o-feature-{}",input.id);
                let item=Observation{id:oid.clone(),text:material.quote.into(),source_ref:material.source_ref.into(),
                    scope:Some(material.node.into()),source_context:None};
                observe(db,taxonomy,actor,&item)?;
                oid
            };
            db.rows("INSERT INTO et_feature_evidence(proposal,group_name,source_ref,input_id,observation,proof)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)",&[&id,group,material.source_ref,&input.id,&observation,&proof.to_string()])?;
        }
    }
    let attempt = log_attempt(db, &input.id, payload, proof)?;
    db.rows("UPDATE et_short_input SET status='linked',proposal=$2,reason=NULL,accepted_attempt=$3::bigint
             WHERE id=$1", &[&input.id, &id, &attempt])?;
    Ok(json!({"status":"linked","receipt":if created {"created"} else {"merged"},
        "id":input.id,"node":material.node,"proposal":id,"attempt_id":attempt,"verification_scope":proof["verification_scope"]}))
}

fn grouped_entry(db:&mut Connection,taxonomy:&Taxonomy,actor:&str,input:&Input,locator:&str,
    claim:&str,row:&manual_rows::Row,line:&FactLine<'_>,node:&kernel_core::Node,group:&str,
    inheritance:Option<Vec<String>>) -> Result<Value> {
    let payload=json!({"fact_line":claim});
    let Some(effect)=row.effect(line.action,line.value) else {return defer(db,input,Some(&payload),"unverified_group_entry")};
    if line.subject!=row.subject || !line.conditions.is_empty() || line.effect.strip_suffix('.').unwrap_or(line.effect)!=effect {
        return defer(db,input,Some(&payload),"unverified_group_entry");
    }
    source_rank::lock_writer(db,&node.id)?;
    if source_rank::current(db,&node.id)?.is_some() {return defer(db,input,Some(&payload),"source_policy_active")}
    let op=if line.action==Action::Read {"读回"} else {"写入"};
    let canonical=format!("{op} {} | {effect}",line.value);
    let material=Material{node:&node.id,source_ref:locator,quote:&row.text,claim:&canonical};
    let proof=json!({"verification_scope":"group_register_entry","source_ref":locator,"subject":row.subject,
        "action":line.action,"value":line.value,"effect":effect,"group":group,"evidence":row.text,"inheritance":inheritance});
    publish_verified(db,taxonomy,actor,input,&payload,&material,&proof,"group-entry","已核对本组字段的动作、值和原文。")
}

fn from_svd(db: &mut Connection, taxonomy: &Taxonomy, actor: &str, input: &Input,
    locator: &str, claim: &str) -> Result<Value> {
    let payload = json!({"fact_line":claim});
    let field = match super::svd::lookup(db,locator) {
        Ok(field) => field,
        Err(e) if e.code != "svd_catalog_error" => return defer(db, input, Some(&payload), e.code),
        Err(e) => return Err(e),
    };
    if !field.active {
        return defer(db, input, Some(&payload), "svd_version_not_active");
    }
    if let Some(line)=FactLine::parse(claim) {
        let action=if line.action==Action::Read {"read"} else {"write"};
        if let Some((node,group))=taxonomy.feature_for(line.subject,action) {
            if let Some(row)=super::features::svd_row(node,group,&field) {
                return grouped_entry(db,taxonomy,actor,input,locator,claim,&row,&line,node,group,
                    Some(super::svd::inheritance(locator)?));
            }
            return defer(db,input,Some(&payload),"unverified_group_entry");
        }
    }
    let Some(node) = taxonomy.device_ip(&field.device, &field.peripheral) else {
        return defer(db, input, Some(&payload), "unmapped_svd_peripheral");
    };
    let mut parts = claim.splitn(3, '|').map(str::trim);
    let subject = parts.next();
    let property = parts.next().unwrap_or("");
    let value = parts.next();
    let Some(expected) = field.properties.get(property).filter(|v|
        subject == Some(field.name.as_str()) && value == Some(v.as_str())) else {
        return defer(db, input, Some(&payload), "unverified_svd_property");
    };
    source_rank::lock_writer(db, &node.id)?;
    if source_rank::current(db, &node.id)?.is_some() {
        return defer(db, input, Some(&payload), "source_policy_active");
    }
    let canonical = format!("{} | {property} | {expected}", field.name);
    let material = Material { node: &node.id, source_ref: locator, quote: expected, claim: &canonical };
    let mut proof = json!({"verification_scope":"svd_field","device":field.device,"field":field.name,
        "source_ref":locator,"property":property,"evidence":expected});
    if matches!(property, "字段说明" | "位宽" | "位偏移") {
        let number = |key| field.properties.get(key).and_then(|s| s.parse::<u32>().ok());
        if let (Some(offset), Some(width)) = (number("位偏移"), number("位宽")) {
            proof["layout"] = json!({"bitOffset":offset,"bitWidth":width});
            if let Some(attributes)=super::svd::register_location(locator)? {
                proof["layout"]["registerLocationVersion"]=json!(2);
                for key in ["peripheralRelativeByteOffset","registerSizeBits","registerAccess"] {
                    if let Some(value)=attributes.get(key) {proof["layout"][key]=value.clone();}
                }
            }
            if let Some(access)=field.properties.get("访问属性") {
                proof["layout"]["fieldAccess"]=json!(access);
            }
        }
    }
    publish_verified(db, taxonomy, actor, input, &payload, &material, &proof,
        "svd-field", "字段及所选属性与已登记版本的 SVD 完整属性值一致。")
}

pub(super) fn contribute(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    locator: &str,
    claim: &str,
    kind: Submission<'_>,
    call_sites: &[crate::CodeCallSite],
    manual_context: Option<&crate::ManualContext>,
) -> Result<Value> {
    if locator.trim().is_empty() || claim.trim().is_empty() {
        return Err(error(
            "invalid_input",
            "source_ref and the submitted fact or claim must both contain text",
        ));
    }
    db.transaction(|db| {
        reading::lock(db, locator, claim)?;
        let context = if let Some(attestation) = manual_context {
            if !matches!(kind, Submission::Fact(_)) || !locator.starts_with("manual:sha256:") {
                return Err(error("invalid_manual_context", "context requires an indexed manual assignment"));
            }
            Some((attestation, super::manual_sources::context_proof(locator, attestation)?))
        } else { None };
        if !call_sites.is_empty() {
            if !matches!(kind,Submission::Fact(_)) || !locator.starts_with("code:sha256:") {
                return Err(error("invalid_call_site","call sites require a versioned code definition"));
            }
            super::code_sources::verify_calls(locator,call_sites)?;
        }
        let result = apply(db, taxonomy, actor, locator, claim, kind)?;
        if let Some(id)=result["proposal"].as_str().filter(|_| result["status"]=="linked") {
            let permitted=db.rows("SELECT 1 FROM et_proposal p JOIN et_observation o ON o.id=p.observation
                WHERE p.id=$1 AND et_allowed(p.id,COALESCE((SELECT e.source_ref FROM et_feature_evidence e
                    WHERE e.proposal=p.id AND e.source_ref=$2 LIMIT 1),o.body->>'source_ref'))", &[id,locator])?;
            if permitted.is_empty() {
                return Ok(json!({"status":"withdrawn","reason":"excluded_from_current","id":result["id"],"historical_proposal":id}));
            }
            if locator.starts_with("code:sha256:") {
                super::code_sources::attach_macros(db,locator,id)?;
            }
        }
        if let Some((attestation, proof)) = context {
            if result["status"] == "linked" {
                let proposal = result["proposal"].as_str().ok_or_else(|| error("database_error","missing linked proposal"))?;
                let input = result["id"].as_str().ok_or_else(|| error("database_error","missing contribution ID"))?;
                db.rows("INSERT INTO et_manual_example_context(proposal,input_id,source_ref,proof)
                         VALUES($1,$2,$3,$4::jsonb) ON CONFLICT (proposal) DO NOTHING",
                        &[proposal,input,&attestation.source_ref,&proof.to_string()])?;
            }
        }
        if !call_sites.is_empty() && result["status"]=="linked" {
            let proposal=result["proposal"].as_str().ok_or_else(||error("database_error","missing linked proposal"))?;
            let data=json!(call_sites).to_string();
            db.rows("INSERT INTO et_code_call_site(proposal,source_ref,line)
                     SELECT $1,x.source_ref,x.line FROM jsonb_to_recordset($2::jsonb) AS x(source_ref text,line integer)
                     ON CONFLICT DO NOTHING",&[proposal,&data])?;
        }
        Ok(result)
    })
}

/// Called inside a transaction holding both intake locks, including when the reader finishes.
pub(super) fn apply(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    locator: &str,
    claim: &str,
    kind: Submission<'_>,
) -> Result<Value> {
    let payload = match kind {
        Submission::Fact(_) => Some(json!({"fact_line":claim})),
        Submission::Text(candidate) => candidate.map(|c| json!(c)),
    };
    // Recheck the active source even for exact re-delivery of an earlier contribution.
    let code = if locator.starts_with("code:sha256:") {
        Some(super::code_sources::lookup(locator)?)
    } else {
        None
    };
    let manual = if locator.starts_with("manual:sha256:") {
        Some(super::manual_sources::lookup(locator)?)
    } else { None };
    let input = reserve_input(db, actor, locator, claim, kind)?;
    if let Some(span) = manual {
        let (Submission::Fact(_), Some(evidence)) = (kind, payload.as_ref()) else {
            return defer(db,&input,payload.as_ref(),"unverified_manual_passage");
        };
        if claim != span.quote {
            return defer(db,&input,payload.as_ref(),"unverified_manual_passage");
        }
        taxonomy.get(&span.node)?;
        source_rank::lock_writer(db,&span.node)?;
        if source_rank::current(db,&span.node)?.is_some() {
            return defer(db,&input,payload.as_ref(),"source_policy_active");
        }
        if input.proposal.is_none() {
            let [page, first, last] = span.segments[0];
            let places: Vec<_> = span.segments.iter().map(|[p,lo,hi]| format!("第 {p} 页 {lo}–{hi} 行")).collect();
            let canonical = format!("此版本手册说明 | {} | {}", span.title, places.join("、"));
            let material = Material{node:&span.node,source_ref:locator,quote:&span.quote,claim:&canonical};
            let mut proof = json!({"verification_scope":"versioned_manual","kind":"manual","file":span.title,
                "sha256":span.digest,"page":page,"start":first,"end":last,
                "context_lines":span.context,"source_ref":locator});
            if span.segments.len() > 1 {
                proof["segments"] = json!(span.segments);
            }
            if span.example.is_some() {
                proof["direct_assignment"] = json!(true);
            }
            return publish_verified(db,taxonomy,actor,&input,evidence,&material,&proof,"manual-passage",
                "手册版本、物理页和完整原文及其上下文与登记索引一致。");
        }
    }
    if let Some(span) = code {
        let (Submission::Fact(_),Some(evidence)) = (kind,payload.as_ref()) else {
            return defer(db,&input,payload.as_ref(),"unverified_source_code");
        };
        if claim!=span.quote {
            return defer(db,&input,payload.as_ref(),"unverified_source_code");
        }
        taxonomy.get(&span.node)?;
        source_rank::lock_writer(db,&span.node)?;
        if source_rank::current(db,&span.node)?.is_some() {
            return defer(db,&input,payload.as_ref(),"source_policy_active");
        }
        if input.proposal.is_none() {
            let scope=if span.integer_macro && span.name.to_ascii_lowercase().ends_with(".c") { "此版本 C 源文件常量定义" }
                else if span.integer_macro { "此版本 SDK 头文件常量定义" }
                else if span.kind=="driver" { "此版本驱动实现" } else { "此版本测试用例源码（无运行回执）" };
            let canonical=format!("{scope} | {} | {}",span.name,span.symbol);
            let material=Material{node:&span.node,source_ref:locator,quote:&span.quote,claim:&canonical};
            let mut proof=json!({"verification_scope":"versioned_code","kind":span.kind,"file":span.name,
                "symbol":span.symbol,"sha256":span.digest,"start":span.first,"end":span.last,"source_ref":locator});
            if span.integer_macro {
                proof["declaration"] = json!("integer_macro");
            }
            return publish_verified(db,taxonomy,actor,&input,evidence,&material,&proof,"code-span",
                "代码段与当前项目登记的文件版本及定义原文一致。");
        }
    }
    if let Some(previous) = &input.proposal {
        if locator.starts_with("svd:") && !super::svd::lookup(db,locator)?.active {
            return defer(db,&input,payload.as_ref(),"svd_version_not_active");
        }
        if payload.is_none() || payload == input.accepted {
            let mut result = json!({"id":input.id,"status":"linked","receipt":"already_present","proposal":previous});
            if let Some(scope) = &input.scope {
                result["verification_scope"] = json!(scope);
            }
            return Ok(result);
        }
    }
    let rows = db.rows(
            "SELECT jsonb_build_object('node',r.node,'version',q.version,'pin',(q.policy->'sources')->r.pin_index)
             FROM et_short_route r JOIN et_source_question q USING(node) WHERE r.locator=$1",
            &[locator.trim()],
        )?;
    let bindings = rows
        .iter()
        .map(|s| parse(s))
        .collect::<Result<Vec<Binding>>>()?;
    let binding = match (resolve(&bindings, claim, kind), kind) {
        (Ok(binding), _) => binding,
        (Err(_), Submission::Fact(_)) if locator.trim().starts_with("svd:sha256:") &&
            locator.trim().split_once('#').is_some_and(|(_,field)| {
                let mut parts=claim.splitn(3,'|').map(str::trim);
                parts.next()==Some(field) && matches!(parts.next(),Some("字段说明"|"位宽"|"位偏移"|"访问属性"))
            }) => return from_svd(db,taxonomy,actor,&input,locator.trim(),claim),
        (Err(reason @ ("unknown_location" | "unmatched_fact")), Submission::Fact(rows)) => {
            if bindings.is_empty() && locator.trim().starts_with("svd:") {
                return from_svd(db, taxonomy, actor, &input, locator.trim(), claim);
            }
            let source = bindings.first().map_or(locator.trim(), |b| b.pin.source_ref.as_str());
            let reserved = FactLine::parse(claim).is_some_and(|line| bindings.iter().any(|b|
                b.registered().is_some_and(|r| r.fact.subject == line.subject
                    && r.fact.action == line.action && r.fact.value == line.value)));
            if let Some(row) = rows.get(source).filter(|_| !reserved) {
                return from_manual(db, taxonomy, actor, &input, source, claim, row);
            }
            return defer(db, &input, payload.as_ref(), reason);
        }
        (Err(_), Submission::Text(None)) if input.waiting.is_some() => {
            return Ok(
                json!({"id":input.id,"status":"pending","reason":"awaiting_independent_reading","attempt_id":input.waiting}),
            )
        }
        (Err(reason), _) => return defer(db, &input, payload.as_ref(), reason),
    };
    let mut scope = match kind {
        Submission::Fact(_) => "registered_fact",
        Submission::Text(_) => "registered_text",
    };
    let mut reading_id = None;
    if let (Submission::Text(_), Some(c)) = (kind, &payload) {
        if !binding.matches_text(claim) {
            let task = reading::task(db, locator, claim)?;
            if task.reader.as_deref() == Some(actor) {
                return defer(db, &input, Some(c), "self_reading");
            }
            if let Some(result) = task.reading {
                let fact = &binding
                    .registered()
                    .ok_or_else(|| error("database_error", "missing registered fact"))?
                    .fact;
                if let Some(reason) = result.disagreement(fact) {
                    let mut receipt = defer(db, &input, Some(c), reason)?;
                    if input.proposal.is_none() {
                        db.rows(
                            "UPDATE et_short_input SET reading_id=$2 WHERE id=$1",
                            &[&input.id, &task.id],
                        )?;
                    }
                    receipt["reading_id"] = json!(task.id);
                    return Ok(receipt);
                }
            } else {
                if input.proposal.is_some() {
                    return defer(db, &input, Some(c), "existing_link_requires_new_evidence");
                }
                let decision = json!({"status":"pending","reason":"awaiting_independent_reading","reading_id":task.id});
                let attempt = log_attempt(db, &input.id, c, &decision)?;
                db.rows("UPDATE et_short_input SET waiting_attempt=$2,reading_id=$3,reason='awaiting_independent_reading' WHERE id=$1",
                            &[&input.id,&attempt,&task.id])?;
                return Ok(
                    json!({"id":input.id,"status":"pending","reason":"awaiting_independent_reading","attempt_id":attempt}),
                );
            }
            scope = "independent_reading";
            reading_id = Some(task.id);
        }
    }
    let (proposal, receipt) = if let Some(previous) = &input.proposal {
        let same_fact = db.rows(
                "SELECT 1 FROM et_short_fact WHERE proposal_id=$1 AND fact_key=sha256(convert_to($2,'UTF8'))",
                &[previous, &binding.material().key()],
            )?;
        if same_fact.is_empty() {
            return defer(db, &input, payload.as_ref(), "would_change_existing_fact");
        }
        (previous.clone(), "already_present")
    } else {
        let (id, created) = link_fact(db, taxonomy, actor, &input.id, &binding.material(),&binding.material().key())?;
        (id, if created { "created" } else { "merged" })
    };
    let mut result = json!({"id":input.id,"status":"linked","receipt":receipt,"node":binding.node,"proposal":proposal});
    let mut attempt = String::new();
    if let Some(c) = &payload {
        let record = binding
            .registered()
            .ok_or_else(|| error("database_error", "missing registered fact"))?;
        let proof = json!({"status":"linked","verification_scope":scope,"reading_id":reading_id,"node":binding.node,
                "proposal":proposal,"policy_version":binding.version,"source_ref":binding.pin.source_ref,
                "fact":record.fact,"evidence":record.evidence});
        attempt = log_attempt(db, &input.id, c, &proof)?;
        result["verification_scope"] = json!(scope);
        result["attempt_id"] = json!(attempt);
    }
    db.rows(
            "UPDATE et_short_input SET status='linked',proposal=$2,reason=NULL,accepted_attempt=NULLIF($3,'')::bigint,
                 waiting_attempt=NULL,reading_id=NULLIF($4,'')::uuid WHERE id=$1",
            &[&input.id, &proposal, &attempt, reading_id.as_deref().unwrap_or("")],
        )?;
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn registered_negative_effect_and_all_qualifiers_are_required() {
        let record: RegisteredFact = serde_json::from_value(json!({
            "fact":{"subject":"S","action":"write","value":1,"effect":"no_clear","conditions":["A","B"]},
            "effect_label":"不：清除","evidence":"fixture"
        })).unwrap();
        let matches = |line| FactLine::parse(line).unwrap().matches(&record);
        assert!(matches("S | 写入 1 | 不：清除 | 条件=B | 条件=A"));
        assert!(!matches("S | 写入 1 | 清除 | 条件=B | 条件=A"));
        assert!(!matches("S | 写入 1 | 不：清除 | 条件=A"));
        assert!(!matches("S | 写入 1 | 不：清除"));
        assert!(!matches("S | 写入 1 | 不：清除 | 条件=A | 条件=C"));
    }
}
