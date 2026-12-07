use super::{error, Result};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{collections::{BTreeMap, BTreeSet}, fs, path::{Path, PathBuf}};

#[derive(Deserialize, Serialize)]
struct Pin {
    sha256: String,
    title: String,
    pages: Vec<[usize; 2]>,
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    bundles: BTreeSet<String>,
    #[serde(default, skip_serializing_if = "BTreeSet::is_empty")]
    retired: BTreeSet<String>,
}

#[derive(Deserialize)]
struct Page {
    sha256: String,
    page: usize,
    passages: BTreeMap<String, Passage>,
    #[serde(default)]
    fragments: BTreeMap<String, String>,
    #[serde(default)]
    bundles: BTreeMap<String, Vec<[usize; 3]>>,
    #[serde(default)]
    examples: BTreeMap<String, Example>,
}

#[derive(Deserialize)]
struct Example { values: Vec<String>, required: Vec<[usize; 3]> }

#[derive(Deserialize)]
struct Passage {
    start: usize,
    end: usize,
    context: Option<[usize; 2]>,
    quote: String,
}

pub(super) struct Span {
    pub node: String,
    pub title: String,
    pub digest: String,
    pub segments: Vec<[usize; 3]>,
    pub context: Option<[usize; 2]>,
    pub quote: String,
    pub example: Option<(String, Vec<[usize; 3]>)>,
}

fn read<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    let bytes = fs::read(path).map_err(|e| error("manual_catalog_error", e.to_string()))?;
    serde_json::from_slice(&bytes).map_err(|e| error("manual_catalog_error", e.to_string()))
}

pub(super) fn active() -> Result<Value> {
    let Some(dir) = std::env::var_os("ET_KERNEL_MANUAL_DIR") else {
        return Ok(serde_json::json!({}));
    };
    let mut pins: BTreeMap<String, Pin> = read(&PathBuf::from(dir).join("active.json"))?;
    for pin in pins.values_mut() {
        pin.bundles.retain(|key| segments(key).is_some_and(|parts|
            parts.len() > 1 && in_scope(&pin.pages, &parts)));
    }
    Ok(serde_json::json!(pins))
}

fn segments(location: &str) -> Option<Vec<[usize; 3]>> {
    fn positive(s: &str) -> Option<usize> {
        s.parse::<usize>().ok().filter(|v| *v > 0 && v.to_string() == s)
    }
    let mut parts = Vec::new();
    for piece in location.split('+') {
        let (page, lines) = piece.strip_prefix('p')?.split_once("-L")?;
        let (first, last) = lines.split_once("-L")?;
        let segment = [positive(page)?, positive(first)?, positive(last)?];
        if segment[0] > 999999 || segment[1] > segment[2] ||
            parts.last().is_some_and(|p: &[usize; 3]| (p[0],p[2]) >= (segment[0],segment[1])) {
            return None;
        }
        parts.push(segment);
    }
    if parts.len() > 1 && parts.first()?[0] == parts.last()?[0] {
        return None;
    }
    Some(parts)
}

fn in_scope(ranges: &[[usize; 2]], parts: &[[usize; 3]]) -> bool {
    ranges.iter().any(|[lo,hi]| *lo <= parts[0][0] && parts[parts.len()-1][0] <= *hi)
}

fn page(dir: &Path, digest: &str, number: usize) -> Result<Page> {
    let shard: Page = read(&dir.join(digest).join(format!("p{number}.json")))?;
    if shard.sha256 != digest || shard.page != number {
        return Err(error("invalid_manual_reference", "indexed page identity mismatch"));
    }
    Ok(shard)
}

fn document_key(name: &str) -> bool {
    if name.is_empty() || matches!(name, "." | "..") { return false; }
    let mut bytes = name.bytes();
    while let Some(c) = bytes.next() {
        if c == b'%' {
            if !(bytes.next().is_some_and(|b| b.is_ascii_hexdigit())
                && bytes.next().is_some_and(|b| b.is_ascii_hexdigit())) { return false; }
        } else if !c.is_ascii_alphanumeric() && !b"-._~".contains(&c) {
            return false;
        }
    }
    true
}

pub(super) fn lookup(locator: &str) -> Result<Span> {
    let invalid = || error("invalid_manual_reference", "expected an indexed complete passage and its physical page");
    let (digest, key) = locator.strip_prefix("manual:sha256:").and_then(|s| s.split_once('#')).ok_or_else(invalid)?;
    let (identity, location) = key.rsplit_once('/').ok_or_else(invalid)?;
    let (node, name) = identity.split_once("/manual/").ok_or_else(invalid)?;
    if !super::code_sources::identifier(node) || !document_key(name)
        || digest.len() != 64 || !digest.bytes().all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)) {
        return Err(invalid());
    }
    let parts = segments(location).ok_or_else(invalid)?;
    let [number,first,last] = parts[0];
    let dir = std::env::var_os("ET_KERNEL_MANUAL_DIR").map(PathBuf::from)
        .ok_or_else(|| error("unknown_manual_source", "no manual catalog configured"))?;
    let mut pins: BTreeMap<String, Pin> = read(&dir.join("active.json"))?;
    let pin = pins.remove(identity).filter(|p| p.sha256 == digest && in_scope(&p.pages, &parts))
        .ok_or_else(|| error("unregistered_manual_version", "source version or page is not active in this scope"))?;
    if pin.retired.contains(location) {
        return Err(invalid());
    }
    let mut shard = page(&dir, digest, number)?;
    let mut example = None;
    let (context, quote) = if parts.len() == 1 {
        let passage = if let Some(p) = shard.passages.remove(&format!("L{first}-L{last}")) {
            p
        } else if first == last {
            let mut found = None;
            for (bundle, meta) in &shard.examples {
                if !pin.bundles.contains(bundle) { continue; }
                let parent = format!("manual:sha256:{digest}#{identity}/{bundle}");
                let section = lookup(&parent)?;
                let lines = section.lines()?;
                let Some((_, text)) = lines.iter().find(|(pos,_)| *pos == (number, first)) else { continue };
                let Some(value) = assignment_value(text) else { continue };
                if !meta.values.iter().any(|v| v == value) ||
                    lines.iter().filter(|(_,s)| assignment_value(s) == Some(value)).count() != 1 { continue; }
                if found.is_some() { return Err(invalid()); }
                example = Some((parent, meta.required.clone()));
                found = Some(Passage { start:first, end:last, context:None, quote:(*text).to_owned() });
            }
            found.ok_or_else(invalid)?
        } else { return Err(invalid()); };
        if (passage.start, passage.end) != (first,last) || passage.quote.trim().is_empty()
            || passage.context.is_some_and(|[lo,hi]|lo == 0 || hi < lo || hi >= first) {
            return Err(invalid());
        }
        (passage.context, passage.quote)
    } else {
        if !pin.bundles.contains(location) || shard.bundles.get(location) != Some(&parts) {
            return Err(invalid());
        }
        let mut fragments = Vec::with_capacity(parts.len());
        for &[number,lo,hi] in &parts {
            if number != shard.page {
                shard = page(&dir, digest, number)?;
            }
            let text = shard.fragments.remove(&format!("L{lo}-L{hi}"))
                .filter(|s| !s.trim().is_empty()).ok_or_else(invalid)?;
            fragments.push(text);
        }
        (None, fragments.join("\n"))
    };
    Ok(Span { node: node.to_owned(), title: pin.title, digest: pin.sha256,
        segments: parts, context, quote, example })
}

fn assignment_value(line: &str) -> Option<&str> {
    let (left, right) = line.trim().strip_suffix(';')?.split_once('=')?;
    let (object, member) = left.trim().split_once('.')?;
    let ident = |s: &str| !s.is_empty() && !s.as_bytes()[0].is_ascii_digit() &&
        s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    (ident(object) && ident(member)).then_some(right.trim())
}

impl Span {
    fn lines(&self) -> Result<Vec<((usize,usize), &str)>> {
        let positions = self.segments.iter().flat_map(|&[p,lo,hi]| (lo..=hi).map(move |i| (p,i)));
        let count = self.quote.split('\n').count();
        if self.segments.iter().try_fold(0usize, |n, &[_,lo,hi]| n.checked_add(hi-lo+1)) != Some(count) {
            return Err(error("invalid_manual_reference", "source lines do not match indexed span"));
        }
        Ok(positions.zip(self.quote.split('\n')).collect())
    }
}

pub(super) fn context_proof(locator: &str, attestation: &crate::ManualContext) -> Result<Value> {
    let invalid = || error("invalid_manual_context", "expected read and cited ranges in the same registered example");
    let core = lookup(locator)?;
    let (parent, required) = core.example.as_ref().ok_or_else(invalid)?;
    if parent != &attestation.source_ref { return Err(invalid()); }
    let section = lookup(&attestation.source_ref)?;
    if attestation.read != section.segments || attestation.cited.is_empty() { return Err(invalid()); }
    let [cp, cl, _] = core.segments[0];
    let cited = &attestation.cited;
    let contains = |p,l| cited.iter().any(|&[page,a,b]| p == page && a <= l && l <= b);
    if !contains(cp,cl) || !cited.iter().all(|&[p,a,b]| a <= b && section.segments.iter()
        .any(|&[page,lo,hi]| p == page && lo <= a && b <= hi)) ||
        cited.windows(2).any(|w| (w[0][0],w[0][2]) >= (w[1][0],w[1][1])) { return Err(invalid()); }
    let lines = section.lines()?;
    let (first, rest) = required.split_first().ok_or_else(invalid)?;
    let covered = |&[p,a,b]: &[usize;3]| (a..=b).all(|l| contains(p,l));
    let precise = cited.contains(&[cp,cl,cl]);
    if !precise && !rest.iter().all(covered) { return Err(invalid()); }
    if !precise && !covered(first) {
        let [p,lo,hi] = *first;
        let body = lines.iter().filter(|((page,line),_)| *page == p && (lo..=hi).contains(line));
        let declarations: Vec<_> = body.clone().filter(|(_,s)| {
            let s = s.trim().strip_prefix("static ").unwrap_or(s.trim()).trim();
            s.starts_with("void ") && s.contains('(')
        }).collect();
        if declarations.len() != 1 { return Err(invalid()); }
        let intro: Vec<_> = body.filter(|((_,i),s)| *i < declarations[0].0.1 && !s.trim().is_empty()).collect();
        if intro.len() < 2 || !covered(&[p,lo,intro.last().unwrap().0.1]) { return Err(invalid()); }
    }
    let mut ranges: Vec<[usize;3]> = Vec::new();
    for ((p,l),_) in lines {
        if contains(p,l) { continue; }
        if let Some(last) = ranges.last_mut() {
            if last[0] == p && last[2] + 1 == l { last[2] = l; continue; }
        }
        ranges.push([p,l,l]);
    }
    Ok(serde_json::json!({"source_ref":attestation.source_ref,"read":section.segments,
        "cited":cited,"supplemented":ranges,"quote":section.quote}))
}
