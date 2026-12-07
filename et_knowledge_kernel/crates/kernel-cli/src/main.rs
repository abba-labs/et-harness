#[cfg(feature = "postgres")]
mod postgres;
#[cfg_attr(not(feature = "postgres"), allow(dead_code))]
mod candidate;

use kernel_core::{Kernel, Node, Observation, Proposal};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct CodeCallSite {
    source_ref: String,
    line: usize,
}
use std::{
    error::Error,
    fs::File,
    io::{self, BufRead, Write},
};

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Request {
    CatalogStatus {},
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    CatalogChildren { parent: Option<String> },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    FeatureSources {node:String, group:String, svd_version:Option<String>},
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    BindFeature {parent:String, label:String, input_id:String, #[serde(default)] support_ids:Vec<String>, expected_revision:i64, target:Option<String>},
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    InsertCatalogGroup {
        expected_revision: i64,
        group: kernel_core::CatalogGroup,
        #[serde(default)]
        preview: bool,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    SvdField { source_ref: String },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    SvdPeripheral { source_ref: String },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    Contribute {
        source_ref: String,
        manual_context: Option<ManualContext>,
        #[serde(default)]
        call_sites: Vec<CodeCallSite>,
        claim: Option<String>,
        fact: Option<String>,
        candidate: Option<candidate::Candidate>,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    GetContribution {
        id: String,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    ReadingTasks { limit: Option<u32> },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    RecordReading { id: String, reading: candidate::Reading },
    Observe {
        item: Observation,
    },
    Lookup {
        observation: Option<String>,
        #[serde(default)]
        clues: String,
        limit: Option<usize>,
    },
    Context {
        node: String,
        after: Option<String>,
        limit: Option<u32>,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    Current {
        node: String,
        group: Option<String>,
        after: Option<String>,
        limit: Option<u32>,
        query: Option<String>,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    Review {
        decision: Decision,
    },
    Submit {
        proposal: Proposal,
        revision: Option<Revision>,
    },
    History {
        #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
        target: String,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    Recheck {
        target: String,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    SetSourcePolicy {
        node: String,
        expected_version: u64,
        policy: Value,
    },
    #[cfg_attr(not(feature = "postgres"), allow(dead_code))]
    SourceHistory {
        node: String,
    },
    ApplyGovernance { id: String, expected_revision: u64, reason: String, changes: Vec<GovernanceChange> },
    GovernanceHistory { node: Option<String>, after: Option<u64>, limit: Option<u32> },
    SourceSupport { node: String, value: String },
    AttestFinding { scope: Value, source_ref: String, quote: String, outcome: bool },
    PublishSvd { id: String, expected_revision: u64, previous: String, source: String, reason: String },
    SvdHistory { device: String },
    Inspect {
        observation: String,
    },
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
#[cfg_attr(not(feature = "postgres"), allow(dead_code))]
#[derive(Serialize)]
struct GovernanceChange {
    kind: String,
    target: String,
    withdrawn: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ManualContext {
    source_ref: String,
    cited: Vec<[usize; 3]>,
    read: Vec<[usize; 3]>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
#[cfg_attr(not(feature = "postgres"), allow(dead_code))]
struct Revision {
    target: String,
    base_version: i64,
}

/// Optimistic preconditions describe exactly the history the reviewer inspected.
#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    id: String,
    target: String,
    chosen: String,
    expected_count: u64,
    expected_review: u64,
    reason: String,
}

fn reply<T: Serialize>(result: Result<T, kernel_core::Error>) -> Value {
    match result {
        Ok(value) => json!({"ok": true, "result": value}),
        Err(error) => json!({"ok": false, "error": error}),
    }
}

fn memory(kernel: &mut Kernel, request: Request) -> Value {
    match request {
        Request::Observe { item } => reply(kernel.observe(item)),
        Request::Lookup {
            observation,
            clues,
            limit,
        } => reply(kernel.lookup(observation.as_deref(), &clues, limit.unwrap_or(10).min(50))),
        Request::Context { node, after, limit } => {
            reply(kernel.context(&node).map(|mut context| {
                if let Some(after) = after {
                    context.proposals.retain(|p| p.proposal.id > after);
                }
                if let Some(limit) = limit {
                    context.proposals.truncate(limit as usize);
                }
                context
            }))
        }
        Request::Submit {
            proposal,
            revision: None,
        } => reply(kernel.submit(proposal)),
        Request::Inspect { observation } => reply(kernel.inspect(&observation)),
        Request::Submit {
            revision: Some(_), ..
        }
        | Request::Contribute { .. }
        | Request::AttestFinding { .. }
        | Request::CatalogStatus {} | Request::CatalogChildren { .. }
        | Request::FeatureSources { .. }
        | Request::BindFeature { .. }
        | Request::InsertCatalogGroup { .. }
        | Request::SvdField { .. }
        | Request::SvdPeripheral { .. }
        | Request::GetContribution { .. }
        | Request::ReadingTasks { .. }
        | Request::RecordReading { .. }
        | Request::Recheck { .. }
        | Request::Review { .. }
        | Request::SetSourcePolicy { .. }
        | Request::SourceHistory { .. }
        | Request::ApplyGovernance { .. } | Request::GovernanceHistory { .. } | Request::SourceSupport { .. }
        | Request::PublishSvd { .. } | Request::SvdHistory { .. }
        | Request::Current { .. }
        | Request::History { .. } => {
            json!({"ok":false,"error":{"code":"requires_postgres","message":"knowledge reviews and current output require PostgreSQL"}})
        }
    }
}

fn main() -> Result<(), Box<dyn Error>> {
    let mut args = std::env::args_os().skip(1);
    let path = args.next().ok_or("usage: kernel-cli TAXONOMY.json")?;
    let nodes: Vec<Node> = serde_json::from_reader(File::open(path)?)?;
    let mode = args
        .next()
        .map(|s| s.into_string().map_err(|_| "invalid backend name"))
        .transpose()?;
    let mut process: Box<dyn FnMut(Request) -> Value> = match mode.as_deref() {
        None => {
            let mut kernel = Kernel::new(nodes)?;
            Box::new(move |request| memory(&mut kernel, request))
        }
        #[cfg(feature = "postgres")]
        Some("--postgres") => {
            let actor = args.next().and_then(|s|s.into_string().ok()).ok_or("supply contributor after --postgres")?;
            if args.len() != 0 { return Err("unexpected arguments after contributor".into()); }
            let mut store = postgres::Store::open(nodes, actor)?;
            let timed = std::env::var("ET_KERNEL_TIMING").as_deref() == Ok("1");
            Box::new(move |request| {
                let before = store.counters();
                let start = timed.then(std::time::Instant::now);
                let mut auto_review = None;
                let mut result = reply(store.handle(request, &mut auto_review));
                match auto_review {
                    Some(postgres::Automatic::SdkReview(value)) => result["auto_review"] = value,
                    Some(postgres::Automatic::SourceSelection(value)) => result["source_selection"] = value,
                    None => {}
                }
                if let Some(start) = start {
                    let after = store.counters();
                    result["timing"] = json!({"kernel_us":start.elapsed().as_micros(),"db_us":after.1-before.1,"db_calls":after.0-before.0});
                }
                result
            })
        }
        _ => return Err("usage: kernel-cli TAXONOMY.json [--postgres CONTRIBUTOR] (build with --features postgres)".into())
    };
    if args.next().is_some() {
        return Err("unexpected extra arguments".into());
    }
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let line = line?;
        if line.trim().is_empty() {
            continue;
        }
        let response = match serde_json::from_str::<Request>(&line) {
            Ok(request) => process(request),
            Err(error) => {
                json!({"ok":false,"error":{"code":"invalid_request","message":error.to_string()}})
            }
        };
        serde_json::to_writer(&mut stdout, &response)?;
        writeln!(stdout)?;
        stdout.flush()?;
    }
    Ok(())
}
