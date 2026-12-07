mod auto_review;
mod catalog;
mod bound_feature;
mod features;
mod governance;
mod publication;
mod code_sources;
mod libpq;
mod manual_rows;
mod manual_sources;
mod review;
mod reading;
mod short;
mod svd;
mod source_rank;
mod findings;

use super::{Request, Revision};
use kernel_core::{Error, Node, Observation, Proposal, Relation, Taxonomy};
use libpq::Connection;
use serde::de::DeserializeOwned;
use serde_json::{json, Value};

type Result<T> = std::result::Result<T, Error>;

fn error(code: &'static str, message: impl Into<String>) -> Error {
    Error {
        code,
        message: message.into(),
    }
}
fn parse<T: DeserializeOwned>(s: &str) -> Result<T> {
    serde_json::from_str(s).map_err(|e| error("database_error", e.to_string()))
}
fn required<T: DeserializeOwned>(rows: Vec<String>, kind: &str, id: &str) -> Result<T> {
    parse(
        rows.first()
            .ok_or_else(|| error("not_found", format!("unknown {kind}: {id}")))?,
    )
}
fn observation(db: &mut Connection, id: &str) -> Result<Observation> {
    required(
        db.rows("SELECT body FROM et_observation WHERE id=$1", &[id])?,
        "observation",
        id,
    )
}
fn existing_proposal(db: &mut Connection, id: &str) -> Result<Proposal> {
    required(
        db.rows("SELECT body FROM et_proposal WHERE id=$1", &[id])?,
        "proposal",
        id,
    )
}
fn parse_rows(rows: Vec<String>) -> Result<Vec<Value>> {
    rows.iter().map(|v| parse(v)).collect()
}

pub struct Store {
    db: Connection,
    taxonomy: Taxonomy,
    catalog_revision: i64,
    catalog_admin: bool,
    actor: String,
    can_review: bool,
    semantic_reader: bool,
    rules: Vec<auto_review::Rule>,
    manual_rows: manual_rows::Rows,
}

pub enum Automatic {
    SdkReview(Value),
    SourceSelection(Value),
}

impl Store {
    pub fn open(mut nodes: Vec<Node>, actor: String) -> Result<Self> {
        if actor.trim().is_empty() {
            return Err(error("invalid_input", "empty actor"));
        }
        nodes.sort_by(|a, b| a.id.cmp(&b.id));
        let catalog = json!(nodes).to_string();
        let mut taxonomy = Taxonomy::new(nodes)?;
        let mut db = Connection::open()?;
        ensure_catalog(&mut db, &catalog)?;
        let mut catalog_revision = 0;
        catalog::refresh(&mut db, &mut taxonomy, &mut catalog_revision)?;
        let rules = auto_review::load(&mut db, &taxonomy)?;
        Ok(Self {
            db,
            rules,
            manual_rows: manual_rows::load()?,
            taxonomy,
            catalog_revision,
            catalog_admin: std::env::var("ET_KERNEL_CATALOG_ADMIN").as_deref() == Ok("1"),
            can_review: std::env::var("ET_KERNEL_CAN_REVIEW").as_deref() == Ok("1"),
            semantic_reader: std::env::var("ET_KERNEL_SEMANTIC_READER").as_deref() == Ok("1"),
            actor,
        })
    }

    pub fn counters(&self) -> (u64, u128) {
        (self.db.calls, self.db.micros)
    }

    pub fn handle(&mut self, request: Request, auto_out: &mut Option<Automatic>) -> Result<Value> {
        // Ordinary card reads fetch the catalog revision in the same snapshot as the cards.
        // New nodes and feature projections need the current taxonomy before routing.
        let check_before_route = match &request {
            Request::Context { node, .. } | Request::Current { node, group: None, .. } =>
                self.taxonomy.get(node).map_or(true, |n| n.register_feature.is_some() || node.starts_with(bound_feature::PREFIX)),
            Request::Current { .. } => true,
            _ => false,
        };
        if check_before_route || matches!(&request, Request::CatalogStatus {} | Request::CatalogChildren { .. } | Request::InsertCatalogGroup { .. } | Request::BindFeature { .. }
            | Request::FeatureSources { .. } | Request::RecordReading { .. } | Request::Contribute { .. } | Request::Observe { .. }
            | Request::Lookup { .. } | Request::AttestFinding { .. }
            | Request::SetSourcePolicy { .. } | Request::SourceHistory { .. } | Request::Submit { .. } | Request::PublishSvd { .. }) {
            catalog::refresh(&mut self.db, &mut self.taxonomy, &mut self.catalog_revision)?;
        }
        if self.semantic_reader {
            return match request {
                Request::ReadingTasks { limit } => reading::tasks(&mut self.db, &self.actor, limit.unwrap_or(32).clamp(1, 128)),
                Request::RecordReading { id, reading } => reading::record(&mut self.db, &self.taxonomy, &self.actor, &id, &reading),
                _ => Err(error("blind_session", "only reading_tasks and record_reading are available")),
            };
        }
        match request {
            Request::AttestFinding { scope, source_ref, quote, outcome } =>
                findings::record(&mut self.db, &self.taxonomy, &self.actor, scope, &source_ref, &quote, outcome),
            Request::FeatureSources {node,group,svd_version} => features::sources(&mut self.db,self.taxonomy.get(&node)?,&group,&self.manual_rows,svd_version.as_deref()),
            Request::CatalogStatus {} => Ok(json!({"revision":self.catalog_revision})),
            Request::BindFeature {parent,label,input_id,support_ids,expected_revision,target} => {
                if !self.catalog_admin {
                    return Err(error("catalog_forbidden","requires a host-provisioned catalog administrator"));
                }
                bound_feature::bind(&mut self.db,&self.taxonomy,&self.actor,&parent,&label,&input_id,&support_ids,expected_revision,self.catalog_revision,target.as_deref())
            }
            Request::CatalogChildren { parent } => Ok(json!({"revision":self.catalog_revision,
                "children":self.taxonomy.directory_children(parent.as_deref())?})),
            Request::InsertCatalogGroup { expected_revision, group, preview } => {
                if !self.catalog_admin {
                    return Err(error("catalog_forbidden", "requires a host-provisioned catalog administrator"));
                }
                catalog::insert(&mut self.db, &self.taxonomy, &self.actor, self.catalog_revision, expected_revision, group, preview)
            }
            Request::SvdPeripheral { source_ref } => svd::peripheral_address(&mut self.db,&source_ref),
            Request::SvdField { source_ref } => {
                let field = svd::lookup(&mut self.db,&source_ref)?;
                Ok(json!({"source_ref":source_ref,"device":field.device,"field":field.name,
                    "active":field.active,"properties":field.properties}))
            }
            Request::ReadingTasks { .. } | Request::RecordReading { .. } =>
                Err(error("reader_forbidden", "requires a host-provisioned semantic reader")),
            Request::Contribute { source_ref, claim, fact, candidate, call_sites, manual_context } => {
                let (line, kind) = match (&claim, &fact, &candidate) {
                    (Some(line), None, c) => (line, short::Submission::Text(c.as_ref())),
                    (None, Some(line), None) => (line, short::Submission::Fact(&self.manual_rows)),
                    _ => return Err(error("invalid_input", "send source_ref and either fact or claim; candidate requires claim")),
                };
                short::contribute(&mut self.db, &self.taxonomy, &self.actor, &source_ref, line, kind,&call_sites,manual_context.as_ref())
            }
            Request::GetContribution { id } => required(
                self.db.rows(include_str!("contribution.sql"), &[&id])?,
                "contribution", &id,
            ),
            Request::Observe { item } => {
                observe(&mut self.db, &self.taxonomy, &self.actor, &item)
            }
            Request::Lookup {
                observation: id,
                clues,
                limit,
            } => {
                let item = id.map(|id| observation(&mut self.db, &id)).transpose()?;
                let query = item
                    .as_ref()
                    .map(|i| i.lookup_clues(&clues))
                    .unwrap_or(clues);
                let limit = limit.unwrap_or(10).min(50) as usize;
                if item.is_none() {
                    let routes=self.taxonomy.feature_routes(&query);
                    if !routes.is_empty() {
                        let mut matches:Vec<Value>=routes.iter().map(|(n,g,path)|json!({"node":n.id,"group":g,"path":path,
                            "ip":n.register_feature.as_ref().unwrap().ip,"matched":[g]})).collect();
                        matches.extend(self.taxonomy.lookup(&query,None,limit)?.into_iter()
                            .filter(|c|!routes.iter().any(|(n,_,_)|n.id==c.node)).map(|c|json!(c)));
                        matches.truncate(limit);
                        return Ok(json!(matches));
                    }
                    if let Some(candidates) = self.taxonomy.gpio_knowledge_candidates(&query) {
                        if candidates.is_empty() || limit == 0 {
                            return Ok(json!([]));
                        }
                        let mut scopes = serde_json::Map::new();
                        for candidate in &candidates {
                            let n = self.taxonomy.get(candidate.node)?;
                            scopes.insert(n.id.clone(), json!(std::iter::once(&n.id)
                                .chain(&n.uses).collect::<Vec<_>>()));
                        }
                        let available: std::collections::BTreeSet<_> = self.db.rows(
                            include_str!("lookup-current.sql"),
                            &[&Value::Object(scopes).to_string(), &code_sources::active_pins()?]
                        )?.into_iter().collect();
                        return Ok(json!(candidates.into_iter().filter(|c| available.contains(c.node))
                            .take(limit).collect::<Vec<_>>()));
                    }
                }
                let candidates=self.taxonomy.lookup(
                    &query,
                    item.as_ref().and_then(|i| i.scope.as_deref()),
                    limit
                )?;
                let potential:Vec<_>=candidates.iter().map(|c|c.node).filter(|s|s.starts_with(bound_feature::PREFIX)).collect();
                let parents=if potential.is_empty() {json!({})} else {
                    parse::<Value>(&self.db.rows("SELECT coalesce(jsonb_object_agg(b.feature,g.definition->>'parent'),'{}'::jsonb)
                        FROM et_bound_feature b JOIN et_catalog_group g ON g.group_id=b.feature
                        WHERE b.feature IN (SELECT jsonb_array_elements_text($1::jsonb))",&[&json!(potential).to_string()])?[0])?
                };
                let cards:Vec<Value>=candidates.into_iter().map(|candidate| {
                    let mut card=json!(candidate);
                    if let Some(parent)=parents.get(candidate.node) {card["feature_parent"]=parent.clone();}
                    card
                }).collect();
                Ok(json!(cards))
            }
            Request::Context { node, after, limit } => self.context(&node, after, limit, false, ""),
            Request::Current { node, group, after, limit, query } => {
                let n=self.taxonomy.get(&node)?;
                let query=query.as_deref().unwrap_or("").trim();
                if group.is_some() || n.register_feature.is_some() {
                    features::current(&mut self.db,n,group.as_deref(),after,limit,query)
                } else {self.context(&node, after, limit, true, query)}
            }
            Request::SetSourcePolicy {
                node,
                expected_version,
                policy,
            } => {
                if !self.can_review {
                    return Err(error(
                        "review_forbidden",
                        "source policies require a host review session",
                    ));
                }
                self.taxonomy.get(&node)?;
                if self.rules.iter().any(|rule| rule.node == node) {
                    return Err(error(
                        "invalid_policy",
                        "this node uses a configured SDK verifier",
                    ));
                }
                let config = serde_json::from_value(policy)
                    .map_err(|e| error("invalid_policy", e.to_string()))?;
                source_rank::configure(&mut self.db, &self.taxonomy, &node, expected_version, &config, &self.actor)
            }
            Request::SourceHistory { node } => {
                self.taxonomy.get(&node)?;
                let rows = self.db.rows(
                    "SELECT to_jsonb(e) FROM et_source_event e WHERE node=$1 OR node=et_effective_question($1) ORDER BY id",
                    &[&node],
                )?;
                Ok(json!(parse_rows(rows)?))
            }
            Request::ApplyGovernance { id, expected_revision, reason, changes } => {
                if !self.can_review {
                    return Err(error("review_forbidden", "requires a host review session"));
                }
                governance::apply(&mut self.db, &self.actor, &id, expected_revision, &reason, &changes)
            }
            Request::GovernanceHistory { node, after, limit } =>
                governance::history(&mut self.db, node.as_deref(), after.unwrap_or(0), limit.unwrap_or(64).min(256)),
            Request::SourceSupport { node, value } =>
                Ok(json!(parse_rows(self.db.rows(include_str!("source-support.sql"), &[&node, &value])?)?)),
            Request::PublishSvd { id, expected_revision, previous, source, reason } => {
                if !self.can_review { return Err(error("review_forbidden","requires a host review session")); }
                publication::publish(&mut self.db,&self.taxonomy,&self.manual_rows,&self.actor,&id,
                                     expected_revision,&previous,&source,&reason)
            }
            Request::SvdHistory {device} => Ok(json!(parse_rows(self.db.rows(
                "SELECT to_jsonb(p) FROM et_svd_publication p WHERE device=$1 ORDER BY revision",&[&device])?)?)),
            Request::Recheck { target } => {
                match self.rules.iter().find(|rule| rule.root == target) {
                    Some(rule) => self.db.transaction(|db| {
                        source_rank::lock_writer(db, &rule.node)?;
                        if source_rank::current(db, &rule.node)?.is_some() {
                            return Err(error(
                                "source_policy_active",
                                "this node uses source selection",
                            ));
                        }
                        auto_review::evaluate(db, rule)
                    }),
                    None => Ok(json!({"status":"not_applicable","reason":"no_configured_rule"})),
                }
            }
            Request::Review { decision } => {
                if !self.can_review {
                    return Err(error(
                        "review_forbidden",
                        "the host must open a review session",
                    ));
                }
                review::record(&mut self.db, &self.actor, &decision)
            }
            Request::Inspect { observation: id } => {
                let row = self.db.rows("SELECT jsonb_build_object('observation',o.body,'contributor',o.actor,
                    'proposals',coalesce((SELECT jsonb_agg(p.body ORDER BY p.id) FROM et_proposal p WHERE p.observation=o.id),'[]'))
                    FROM et_observation o WHERE o.id=$1", &[&id])?;
                required(row, "observation", &id)
            }
            Request::Submit { proposal, revision } => {
                let taxonomy = &self.taxonomy;
                let actor = &self.actor;
                let (receipt, verdict) = self.db.transaction(|db| {
                    db.rows("SELECT pg_advisory_xact_lock_shared(1481639252)", &[])?;
                    source_rank::lock_writer(db, &proposal.node)?;
                    let receipt = submit(db, taxonomy, actor, &proposal, revision.as_ref())?;
                    let replay =
                        receipt == "already_present" || receipt["receipt"] == "already_present";
                    let ranked = if replay {
                        source_rank::current(db, &proposal.node)?
                    } else {
                        source_rank::refresh(db, &proposal.node, actor, Some(&proposal.id))?
                    };
                    if let Some(answer) = ranked {
                        return Ok((receipt, Some(Automatic::SourceSelection(answer))));
                    }
                    if !self.rules.iter().any(|rule| rule.node == proposal.node) {
                        return Ok((receipt, None));
                    }
                    let root = db.rows(
                        "SELECT root_id FROM et_proposal WHERE id=$1",
                        &[&proposal.id],
                    )?;
                    let verdict = self
                        .rules
                        .iter()
                        .find(|rule| rule.root == root[0] && rule.node == proposal.node)
                        .map(|rule| auto_review::evaluate(db, rule))
                        .transpose()?;
                    Ok((receipt, verdict.map(Automatic::SdkReview)))
                })?;
                *auto_out = verdict;
                Ok(receipt)
            }
            Request::History { target } => required(
                self.db.rows(include_str!("history.sql"), &[&target])?,
                "revision root",
                &target,
            ),
        }
    }
    fn context(
        &mut self,
        id: &str,
        after: Option<String>,
        limit: Option<u32>,
        current_only: bool,
        query: &str,
    ) -> Result<Value> {
        let node = self.taxonomy.get(id)?;
        let bound_parent=if id.starts_with(bound_feature::PREFIX) {
            self.db.rows("SELECT g.definition->>'parent' FROM et_catalog_group g JOIN et_bound_feature b ON b.feature=g.group_id
                WHERE b.feature=$1",&[id])?.into_iter().next()
        } else {None};
        let projection=if bound_parent.is_some() {
            bound_feature::cards(&mut self.db,id,current_only,after.as_deref(),limit,query)?
        } else {None};
        let page_size=limit;
        let ids = json!(std::iter::once(&node.id)
            .chain(&node.uses)
            .collect::<Vec<_>>())
        .to_string();
        let first_page = after.as_deref().unwrap_or("").is_empty() && limit != Some(0);
        let limit = limit.map(|n| n.to_string()).unwrap_or_default();
        let pins = if current_only { code_sources::active_pins()? } else { "{}".into() };
        let rows = self.db.rows(
            include_str!("context.sql"),
            &[
                &ids,
                &after.unwrap_or_default(),
                &limit,
                if current_only { "true" } else { "false" },
                query,
                &pins,
            ],
        )?;
        let mut result: Value = parse(&rows[0])?;
        let revision = result.as_object_mut().and_then(|r| r.remove("catalog_revision"))
            .and_then(|v| v.as_i64()).ok_or_else(|| error("catalog_error", "missing card snapshot revision"))?;
        if revision > self.catalog_revision {
            catalog::refresh(&mut self.db, &mut self.taxonomy, &mut self.catalog_revision)?;
        }
        let node = self.taxonomy.get(id)?;
        result["node"] = json!(node);
        if let Some(parent)=bound_parent {result["feature_parent"]=json!(parent);}
        if let (Some(projected),Some(cards))=(projection,result["proposals"].as_array_mut()) {
            cards.extend(projected);
            cards.sort_by(|a,b|a["proposal"]["id"].as_str().cmp(&b["proposal"]["id"].as_str()));
            cards.dedup_by(|a,b|a["proposal"]["id"]==b["proposal"]["id"]);
            if let Some(size)=page_size {cards.truncate(size as usize);}
        }
        if let Some(cards)=result["proposals"].as_array_mut() {
            for card in cards.iter_mut().filter(|card|card["verification_scope"]=="svd_field") {
                if let Some(layout)=card.pointer_mut("/verification/layout").and_then(Value::as_object_mut) {
                    if layout.get("registerLocationVersion").and_then(Value::as_u64)!=Some(2) {
                        // Earlier experimental register indexes could conflate duplicate register names.
                        // The field's own bit layout and access were verified independently.
                        for key in ["registerByteOffset","peripheralRelativeByteOffset","registerSizeBits","registerAccess"] {
                            layout.remove(key);
                        }
                    }
                }
            }
        }
        if current_only && first_page && result["proposals"].as_array().is_some_and(Vec::is_empty) {
            let mut scopes = serde_json::Map::new();
            for child in self.taxonomy.children(id) {
                scopes.insert(child.id.clone(), json!(self.taxonomy.browse_scopes(child)));
            }
            // A filtered miss can still have current facts at this node.
            if !query.is_empty() {
                scopes.insert(id.to_owned(), json!(std::iter::once(&node.id)
                    .chain(&node.uses).collect::<Vec<_>>()));
            }
            let available: std::collections::BTreeSet<_> = if scopes.is_empty() {
                Default::default()
            } else {
                self.db.rows(include_str!("lookup-current.sql"),
                    &[&Value::Object(scopes).to_string(), &pins])?
                    .into_iter().collect()
            };
            if !available.contains(id) {
                result["available_children"] = json!(self.taxonomy.children(id)
                    .filter(|child| available.contains(&child.id))
                    .map(|child| json!({"node":child.id,"label":child.label})).collect::<Vec<_>>());
            }
        }
        Ok(result)
    }
}

// Validate the taxonomy before migrating. Concurrent first opens serialize on the catalog lock.
fn ensure_catalog(db: &mut Connection, catalog: &str) -> Result<()> {
    fn version(db: &mut Connection, catalog: &str) -> Result<i32> {
        if db
            .rows(
                "SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
            WHERE n.nspname=current_schema() AND c.relname='et_catalog'",
                &[],
            )?
            .is_empty()
        {
            return Ok(0);
        }
        let rows = db.rows(
            "SELECT schema_version FROM et_catalog WHERE singleton AND nodes=$1::jsonb",
            &[catalog],
        )?;
        match rows.first().map(String::as_str) {
            Some("1") => Ok(1),
            Some("2") => Ok(2),
            Some("3") => Ok(3),
            Some("4") => Ok(4),
            Some("5") => Ok(5),
            Some("6") => Ok(6),
            Some("7") => Ok(7),
            Some("8") => Ok(8),
            Some("9") => Ok(9),
            Some("10") => Ok(10),
            Some("11") => Ok(11),
            Some("12") => Ok(12),
            Some("13") => Ok(13),
            Some("14") => Ok(14),
            _ => Err(error(
                "catalog_mismatch",
                "unsupported schema or different human taxonomy",
            )),
        }
    }
    fn ddl(db: &mut Connection, sql: &str) -> Result<()> {
        for statement in sql.split(';').map(str::trim).filter(|s| !s.is_empty()) {
            db.rows(statement, &[])?;
        }
        Ok(())
    }
    if version(db, catalog)? == 14 {
        return Ok(());
    }
    db.transaction(|db| {
        db.rows("SELECT pg_advisory_xact_lock(1481639251)", &[])?;
        match version(db, catalog)? {
            14 => return Ok(()),
            0 => {
                ddl(db, include_str!("schema.sql"))?;
                db.rows(
                    "INSERT INTO et_catalog VALUES(true,1,$1::jsonb) ON CONFLICT DO NOTHING",
                    &[catalog],
                )?;
            }
            _ => {}
        }
        // Re-read the committed catalog after bootstrap, including its taxonomy.
        if version(db, catalog)? == 1 {
            ddl(db, include_str!("review-schema.sql"))?;
        }
        if version(db, catalog)? < 3 {
            ddl(db, include_str!("source-schema.sql"))?;
        }
        if version(db, catalog)? < 4 {
            ddl(db, include_str!("short-schema.sql"))?;
        }
        if version(db, catalog)? < 5 {
            ddl(db, include_str!("candidate-schema.sql"))?;
        }
        if version(db, catalog)? < 6 {
            ddl(db, include_str!("reading-schema.sql"))?;
        }
        if version(db, catalog)? < 7 {
            ddl(db, include_str!("catalog-schema.sql"))?;
        }
        if version(db, catalog)? < 8 {
            ddl(db, include_str!("feature-schema.sql"))?;
        }
        if version(db,catalog)? < 9 {
            ddl(db, include_str!("bound-feature-schema.sql"))?;
        }
        if version(db, catalog)? < 10 {
            ddl(db, include_str!("code-callsite-schema.sql"))?;
        }
        if version(db, catalog)? < 11 {
            ddl(db, include_str!("manual-context-schema.sql"))?;
        }
        if version(db, catalog)? < 12 {
            ddl(db, include_str!("governance-schema.sql"))?;
        }
        if version(db,catalog)? < 13 {
            ddl(db, include_str!("finding-schema.sql"))?;
        }
        ddl(db, include_str!("code-macro-schema.sql"))?;
        db.rows(
            "UPDATE et_catalog SET schema_version=14 WHERE singleton",
            &[],
        )?;
        Ok(())
    })
}

fn observe(db: &mut Connection, taxonomy: &Taxonomy, actor: &str, item: &Observation) -> Result<Value> {
    taxonomy.validate_observation(item)?;
    let body = json!(item).to_string();
    let inserted = db.rows(
        "INSERT INTO et_observation(id,body,actor) VALUES($1,$2::jsonb,$3)
         ON CONFLICT(id) DO NOTHING RETURNING id", &[&item.id, &body, actor])?;
    if !inserted.is_empty() {
        return Ok(json!("created"));
    }
    if db.rows("SELECT 1 FROM et_observation WHERE id=$1 AND body=$2::jsonb AND actor=$3",
               &[&item.id, &body, actor])?.is_empty() {
        return Err(error("id_conflict", format!("observation ID already in use: {}",item.id)));
    }
    Ok(json!("already_present"))
}

fn submit(
    db: &mut Connection,
    taxonomy: &Taxonomy,
    actor: &str,
    proposal: &Proposal,
    revision: Option<&Revision>,
) -> Result<Value> {
    let item = observation(db, &proposal.observation)?;
    let linked = proposal
        .link
        .as_ref()
        .map(|l| existing_proposal(db, &l.target))
        .transpose()?;
    taxonomy.validate_proposal(proposal, &item, linked.as_ref())?;
    let mut seen = 0_i64;
    let mut version = Some(1);
    let mut root = &proposal.id;
    let mut base = String::new();
    // A same-node contradiction against a named proposal is also a correction candidate.
    // Across taxonomy scopes the two assertions may both apply, so retain only the link.
    let inferred: Option<Revision> = match (&proposal.link, linked.as_ref(), revision) {
        (Some(link), Some(target), None)
            if link.relation == Relation::Conflicts && target.node == proposal.node =>
        {
            // Preserve the identity of standalone v1 conflicts on replay.
            let rows = db.rows(
                    "SELECT jsonb_build_object('target',root_id,'base_version',coalesce(version,seen_version))
                     FROM et_proposal WHERE id=$1 AND NOT EXISTS (
                         SELECT 1 FROM et_proposal old WHERE old.id=$2 AND old.root_id=old.id)",
                    &[&target.id, &proposal.id],
                )?;
            rows.first().map(|row| parse(row)).transpose()?
        }
        _ => None,
    };
    if let Some(rev) = revision.or(inferred.as_ref()) {
        root = &rev.target;
        if root == &proposal.id || rev.base_version < 1 {
            return Err(error(
                "invalid_input",
                "a revision needs a new ID and a positive base version",
            ));
        }
        let node = db.rows(
            "SELECT node FROM et_proposal WHERE id=$1 AND root_id=id FOR UPDATE",
            &[root],
        )?;
        if node
            .first()
            .ok_or_else(|| error("not_found", "unknown revision root"))?
            != &proposal.node
        {
            return Err(error("invalid_input", "revision must keep the target node"));
        }
        // READ COMMITTED gets a new snapshot after acquiring the root lock.
        let current = db.rows(
            "SELECT max(version) FROM et_proposal WHERE root_id=$1",
            &[root],
        )?;
        seen = current[0]
            .parse()
            .map_err(|_| error("database_error", "invalid head version"))?;
        if rev.base_version > seen {
            return Err(error("invalid_input", "base version is newer than head"));
        }
        version = (rev.base_version == seen).then_some(seen + 1);
        base = rev.base_version.to_string();
    }
    let body = json!(proposal).to_string();
    let v = version.map(|n: i64| n.to_string()).unwrap_or_default();
    let args = [
        &*proposal.id,
        &body,
        actor,
        root,
        &base,
        &seen.to_string(),
        &v,
    ];
    let inserted = db.rows(
        "INSERT INTO et_proposal(id,body,actor,root_id,base_version,seen_version,version)
        VALUES($1,$2::jsonb,$3,$4,NULLIF($5,'')::bigint,$6::bigint,NULLIF($7,'')::bigint)
        ON CONFLICT DO NOTHING RETURNING id",
        &args,
    )?;
    let receipt = if inserted.is_empty() {
        "already_present"
    } else {
        "created"
    };
    if inserted.is_empty() {
        let rows = db.rows("SELECT jsonb_build_object('version',version,'seen_version',seen_version,'version_conflict',version IS NULL)
            FROM et_proposal WHERE id=$1 AND body=$2::jsonb AND actor=$3 AND root_id=$4 AND base_version IS NOT DISTINCT FROM NULLIF($5,'')::bigint",
            &args[..5])?;
        let Some(saved) = rows.first() else {
            return Err(error(
                "id_conflict",
                format!("proposal ID already in use: {}", proposal.id),
            ));
        };
        if revision.is_some() {
            let mut result: Value = parse(saved)?;
            result["receipt"] = json!(receipt);
            return Ok(result);
        }
    }
    Ok(if revision.is_none() {
        json!(receipt)
    } else {
        json!({"receipt":receipt,"version":version,"seen_version":seen,"version_conflict":version.is_none()})
    })
}
