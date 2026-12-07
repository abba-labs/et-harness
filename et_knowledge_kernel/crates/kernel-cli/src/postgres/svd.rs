use super::{error, libpq::Connection, Result};
use serde::Deserialize;
use std::{collections::BTreeMap, fs, path::PathBuf};

#[derive(Deserialize)]
struct Index {
    device: String,
    peripherals: BTreeMap<String, u32>,
}

pub(super) struct Field {
    pub device: String,
    pub peripheral: String,
    pub name: String,
    pub active: bool,
    pub properties: BTreeMap<String, String>,
}

fn source(locator: &str) -> Result<(PathBuf, &str, &str, Index)> {
    let invalid = || error("invalid_svd_reference", "expected a versioned SVD locator");
    let (digest, name) = locator.strip_prefix("svd:sha256:").and_then(|s| s.split_once('#')).ok_or_else(invalid)?;
    if digest.len() != 64 || !digest.bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c)) {
        return Err(invalid());
    }
    let catalog = std::env::var_os("ET_KERNEL_SVD_DIR").map(PathBuf::from)
        .ok_or_else(|| error("unknown_svd_version", "no source catalog configured"))?;
    let version = catalog.join(digest);
    let manifest = fs::read(version.join("index.json")).map_err(|e| {
        error(if e.kind() == std::io::ErrorKind::NotFound {"unknown_svd_version"} else {"svd_catalog_error"}, e.to_string())
    })?;
    let corrupt = |e: serde_json::Error| error("svd_catalog_error", e.to_string());
    let index: Index = serde_json::from_slice(&manifest).map_err(corrupt)?;
    Ok((catalog, digest, name, index))
}

pub(super) fn device(edition: &str) -> Result<String> {
    if edition.contains('#') { return Err(error("invalid_svd_reference","expected edition without field")); }
    Ok(source(&format!("{edition}#"))?.3.device)
}

fn available(db: &mut Connection, device:&str, locator:&str, digest:&str) -> Result<bool> {
    Ok(active_source(db,device)? == format!("svd:sha256:{digest}") &&
       !db.rows("SELECT 1 WHERE et_allowed(NULL,$1)",&[locator])?.is_empty())
}

pub(super) fn peripheral_address(db: &mut Connection, locator: &str) -> Result<serde_json::Value> {
    let (catalog,digest,name,index) = source(locator)?;
    let ip = name.strip_suffix("/baseAddress").ok_or_else(||error("invalid_svd_reference",name))?;
    if !index.peripherals.contains_key(ip) { return Err(error("unknown_svd_peripheral",ip)); }
    let active = available(db,&index.device,locator,digest)?;
    let data = fs::read(catalog.join("peripheral-addresses-v1").join(format!("{digest}.json")))
        .map_err(|e|error("svd_address_index_unavailable",e.to_string()))?;
    let rows:BTreeMap<String,String> = serde_json::from_slice(&data)
        .map_err(|e|error("svd_catalog_error",e.to_string()))?;
    Ok(serde_json::json!({"source_ref":locator,"device":index.device,"peripheral":ip,
        "active":active,"baseAddress":rows.get(ip)}))
}

pub(super) fn inheritance(locator: &str) -> Result<Vec<String>> {
    let (catalog,digest,name,index)=source(locator)?;
    let group=name.split('.').next().unwrap();
    let bytes=fs::read(catalog.join("peripheral-inheritance-v1").join(format!("{digest}.json")))
        .map_err(|e| error("svd_inheritance_index_unavailable",e.to_string()))?;
    let parents:BTreeMap<String,String>=serde_json::from_slice(&bytes).map_err(|e|error("svd_catalog_error",e.to_string()))?;
    let mut path=vec![group.to_owned()];
    while let Some(p)=parents.get(path.last().unwrap()) {
        if path.contains(p) || !index.peripherals.contains_key(p) { return Err(error("svd_catalog_error","invalid inheritance chain")); }
        path.push(p.clone());
    }
    Ok(path)
}

pub(super) fn active_source(db:&mut Connection,device:&str) -> Result<String> {
    if let Some(edition)=db.rows("SELECT source FROM et_svd_binding WHERE device=$1 AND active",&[device])?.pop() {
        return Ok(edition);
    }
    let Some(catalog)=std::env::var_os("ET_KERNEL_SVD_DIR") else {return Ok(String::new())};
    match fs::read_to_string(PathBuf::from(catalog).join("active").join(device)) {
        Ok(d) => Ok(format!("svd:sha256:{}",d.trim())),
        Err(e) if e.kind()==std::io::ErrorKind::NotFound => Ok(String::new()),
        Err(e) => Err(error("svd_catalog_error",e.to_string()))
    }
}

pub(super) fn lookup(db: &mut Connection, locator: &str) -> Result<Field> {
    let (catalog,digest,name,index) = source(locator)?;
    let (peripheral,path) = name.split_once('.').ok_or_else(||error("invalid_svd_reference",name))?;
    let version = catalog.join(digest);
    let corrupt = |e: serde_json::Error| error("svd_catalog_error", e.to_string());
    let missing = || error("unknown_svd_field", name);
    let shard = index.peripherals.get(peripheral).ok_or_else(missing)?;
    let bytes = fs::read(version.join(format!("{shard}.json"))).map_err(|e| error("svd_catalog_error", e.to_string()))?;
    let mut rows: BTreeMap<String, BTreeMap<String, String>> = serde_json::from_slice(&bytes).map_err(corrupt)?;
    let properties = rows.remove(path).ok_or_else(missing)?;
    let active = available(db,&index.device,locator,digest)?;
    Ok(Field { device: index.device, peripheral: peripheral.into(), name: name.into(), active, properties })
}

/// Immutable source attributes of the selected field's own register. Older
/// source catalogs may have no location index; the original proof still works.
pub(super) fn register_location(locator:&str) -> Result<Option<serde_json::Value>> {
    let (catalog,digest,name,index)=source(locator)?;
    let Some((ip,path))=name.split_once('.') else {return Ok(None)};
    let Some((register,_))=path.rsplit_once('.') else {return Ok(None)};
    let Some(shard)=index.peripherals.get(ip) else {return Ok(None)};
    let file=catalog.join("register-locations-v2").join(digest).join(format!("{shard}.json"));
    let data=match fs::read(file) {
        Ok(data)=>data,
        Err(e) if e.kind()==std::io::ErrorKind::NotFound=>return Ok(None),
        Err(e)=>return Err(error("svd_catalog_error",e.to_string())),
    };
    let mut locations:BTreeMap<String,serde_json::Value>=serde_json::from_slice(&data)
        .map_err(|e|error("svd_catalog_error",e.to_string()))?;
    Ok(locations.remove(register))
}
