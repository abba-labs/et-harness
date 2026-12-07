use super::{error, Result};
use serde::Deserialize;
use std::{collections::BTreeMap, fs, path::PathBuf};

#[derive(Deserialize)]
struct FileIndex {
    node: String,
    kind: String,
    name: String,
    sha256: String,
    functions: BTreeMap<String, [usize; 2]>,
    lines: Vec<String>,
}

pub(super) struct Span {
    pub node: String,
    pub kind: String,
    pub name: String,
    pub digest: String,
    pub symbol: String,
    pub first: usize,
    pub last: usize,
    pub quote: String,
    pub integer_macro: bool,
}

pub(super) fn identifier(s: &str) -> bool {
    s.starts_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
        && s.bytes().all(|c| c.is_ascii_alphanumeric() || b"_.-".contains(&c))
}

/// One snapshot per read request, including for long-lived agent sessions.
pub(super) fn active_pins() -> Result<String> {
    let mut pins = if let Some(dir) = std::env::var_os("ET_KERNEL_CODE_DIR") {
        let data = fs::read(PathBuf::from(dir).join("active.json"))
            .map_err(|e| error("code_catalog_error", e.to_string()))?;
        let code: BTreeMap<String,String> = serde_json::from_slice(&data)
            .map_err(|e| error("code_catalog_error", e.to_string()))?;
        serde_json::json!(code)
    } else { serde_json::json!({}) };
    pins["@manual"] = super::manual_sources::active()?;
    Ok(pins.to_string())
}


pub(super) fn lookup(locator: &str) -> Result<Span> {
    let invalid = || error("invalid_code_reference", "expected a registered source version, scope and unique definition");
    let (digest, key) = locator.strip_prefix("code:sha256:").and_then(|s| s.split_once('#')).ok_or_else(invalid)?;
    let (identity, symbol) = key.rsplit_once('/').ok_or_else(invalid)?;
    let parts: Vec<_> = identity.split('/').collect();
    if parts.len()!=3 || !parts.iter().all(|s| identifier(s)) || !identifier(symbol)
        || !matches!(parts[1], "driver" | "test") || digest.len()!=64
        || !digest.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
        return Err(invalid());
    }
    let dir=std::env::var_os("ET_KERNEL_CODE_DIR").map(PathBuf::from)
        .ok_or_else(||error("unknown_code_source","no project code catalog configured"))?;
    let read = |p: PathBuf| fs::read(p).map_err(|e| error("code_catalog_error",e.to_string()));
    let bad = |e: serde_json::Error| error("code_catalog_error",e.to_string());
    let pins: BTreeMap<String,String> = serde_json::from_slice(&read(dir.join("active.json"))?).map_err(bad)?;
    if !pins.get(identity).is_some_and(|v|v==digest) {
        return Err(error("unregistered_code_version","source identity or version is not active in this project"));
    }
    let file: FileIndex=serde_json::from_slice(&read(dir.join(digest).join(format!("{identity}.json")))?).map_err(bad)?;
    if file.node!=parts[0] || file.kind!=parts[1] || file.name!=parts[2] || file.sha256!=digest {
        return Err(invalid());
    }
    let suffix = file.name.to_ascii_lowercase();
    let index_name = if suffix.ends_with(".h") { Some(".indices/header-literals-v1.json") }
        else if suffix.ends_with(".c") { Some(".indices/source-literals-v1.json") } else { None };
    let macro_index = dir.join(digest).join(index_name.unwrap_or(""));
    let macro_span = if index_name.is_some() && macro_index.try_exists()
        .map_err(|e|error("code_catalog_error",e.to_string()))? {
        let declarations: BTreeMap<String,[usize;2]> = serde_json::from_slice(&read(macro_index)?).map_err(bad)?;
        declarations.get(symbol).copied()
    } else { None };
    let ([first,last], integer_macro) = match (file.functions.get(symbol), macro_span) {
        (Some(span), None) => (*span, false),
        (None, Some(span)) => (span, true),
        _ => return Err(invalid()),
    };
    if first==0 || last<first || last>file.lines.len() {
        return Err(invalid());
    }
    Ok(Span{quote:file.lines[first-1..last].join("\n"),node:file.node,kind:file.kind,name:file.name,
            digest:file.sha256,symbol:symbol.to_owned(),first,last,integer_macro})
}

#[derive(Deserialize)]
struct MacroIndex {
    pins: BTreeMap<String, String>,
    functions: BTreeMap<String, Vec<String>>,
    definitions: BTreeMap<String, serde_json::Value>,
}

/// Macro evidence comes only from the registered source index. A client sends the function as usual.
pub(super) fn attach_macros(db: &mut super::libpq::Connection, locator: &str, proposal: &str) -> Result<()> {
    let node = locator.split_once('#').and_then(|(_,key)| key.split('/').next()).unwrap_or("");
    let root = PathBuf::from(std::env::var_os("ET_KERNEL_CODE_DIR")
        .ok_or_else(||error("unknown_code_source","no code catalog"))?);
    let path = root.join(format!("{node}.macro-uses-v1.json"));
    let io = |e:std::io::Error| error("code_catalog_error", e.to_string());
    let bad = |e:serde_json::Error| error("code_catalog_error", e.to_string());
    if !path.try_exists().map_err(io)? { return Ok(()); }
    let index: MacroIndex = serde_json::from_slice(&fs::read(path).map_err(io)?).map_err(bad)?;
    let Some(refs) = index.functions.get(locator) else { return Ok(()); };
    let mut pins: BTreeMap<String,String> = serde_json::from_slice(&fs::read(root.join("active.json")).map_err(io)?).map_err(bad)?;
    pins.retain(|id,_| id.split('/').next()==Some(node));
    if pins != index.pins { return Ok(()); }
    let invalid = ||error("code_catalog_error","macro definition differs from registered source");
    let mut shards = BTreeMap::new();
    let mut rows = Vec::new();
    for source in refs {
        let (sha,key) = source.strip_prefix("code:sha256:").and_then(|s|s.split_once('#')).ok_or_else(invalid)?;
        let (owner,symbol) = key.rsplit_once('/').ok_or_else(invalid)?;
        if pins.get(owner).map(String::as_str)!=Some(sha) { return Err(invalid()); }
        let item = index.definitions.get(source).ok_or_else(invalid)?;
        if !shards.contains_key(owner) {
            let shard: FileIndex = serde_json::from_slice(&fs::read(root.join(sha).join(format!("{owner}.json"))).map_err(io)?).map_err(bad)?;
            shards.insert(owner,shard);
        }
        let file=&shards[owner];
        let lo=item["start"].as_u64().ok_or_else(invalid)? as usize;
        let hi=item["end"].as_u64().ok_or_else(invalid)? as usize;
        if file.sha256!=sha || file.node!=node || item["file"]!=file.name || item["symbol"]!=symbol ||
            lo==0 || hi<lo || hi>file.lines.len() || item["quote"]!=file.lines[lo-1..hi].join("\n") {
            return Err(invalid());
        }
        rows.push(serde_json::json!({"source_ref":source,"definition":item}));
    }
    let data=serde_json::json!(rows).to_string();
    db.rows("INSERT INTO et_code_macro SELECT x.source_ref,x.definition FROM jsonb_to_recordset($1::jsonb)
             x(source_ref text,definition jsonb) ORDER BY x.source_ref ON CONFLICT DO NOTHING",&[&data])?;
    db.rows("INSERT INTO et_code_macro_use SELECT $1,x.source_ref,$3::jsonb FROM jsonb_to_recordset($2::jsonb)
             x(source_ref text) ORDER BY x.source_ref ON CONFLICT (proposal,source_ref) DO UPDATE SET pins=excluded.pins
             WHERE et_code_macro_use.pins<>excluded.pins",&[proposal,&data,&serde_json::json!(pins).to_string()])?;
    Ok(())
}

pub(super) fn verify_calls(primary: &str, sites: &[crate::CodeCallSite]) -> Result<()> {
    let target = lookup(primary)?;
    let invalid = || error("invalid_call_site", "expected a same-scope, current source line calling the unique definition");
    if target.integer_macro { return Err(invalid()); }
    let root = PathBuf::from(std::env::var_os("ET_KERNEL_CODE_DIR").ok_or_else(invalid)?);
    let read = |p: PathBuf| fs::read(p).map_err(|e|error("code_catalog_error",e.to_string()));
    let bad = |e:serde_json::Error| error("code_catalog_error",e.to_string());
    let pins:BTreeMap<String,String>=serde_json::from_slice(&read(root.join("active.json"))?).map_err(bad)?;
    // A bare C call does not disambiguate two different definitions of the same
    // symbol in the active files of this IP (for example, two static helpers).
    let mut definitions=0;
    for (id,digest) in pins.iter().filter(|(id,_)|id.split('/').next()==Some(target.node.as_str())) {
        let index:FileIndex=serde_json::from_slice(&read(root.join(digest).join(format!("{id}.json")))?).map_err(bad)?;
        definitions+=usize::from(index.functions.contains_key(&target.symbol));
    }
    if definitions!=1 { return Err(invalid()); }
    let mut grouped:BTreeMap<&str,Vec<usize>>=BTreeMap::new();
    for s in sites { grouped.entry(&s.source_ref).or_default().push(s.line); }
    for (source,lines) in grouped {
        let caller=lookup(source)?;
        if source==primary || caller.node!=target.node || caller.integer_macro { return Err(invalid()); }
        if caller.digest!=target.digest && target.quote.split('{').next().unwrap_or("")
            .split_whitespace().any(|word|word=="static") { return Err(invalid()); }
        let index:BTreeMap<String,Vec<usize>>=serde_json::from_slice(
            &read(root.join(caller.digest).join("direct-calls-v1.json"))?).map_err(bad)?;
        let calls=index.get(&target.symbol).ok_or_else(invalid)?;
        if lines.iter().any(|n| *n<caller.first || *n>caller.last || calls.binary_search(n).is_err()) {
            return Err(invalid());
        }
    }
    Ok(())
}
