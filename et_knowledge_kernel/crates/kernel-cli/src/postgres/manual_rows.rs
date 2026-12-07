use super::{error, Result};
use crate::candidate::Action;
use serde::Deserialize;
use std::{collections::BTreeMap, fs::File, io::BufReader};

#[derive(Deserialize)]
pub(super) struct Row {
    pub scope: String,
    pub subject: String,
    pub text: String,
}

pub(super) type Rows = BTreeMap<String, Row>;

pub(super) fn load() -> Result<Rows> {
    let Some(path) = std::env::var_os("ET_KERNEL_MANUAL_ROWS") else {
        return Ok(Rows::new());
    };
    let file = File::open(path).map_err(|e| error("invalid_manual_index", e.to_string()))?;
    serde_json::from_reader(BufReader::new(file))
        .map_err(|e| error("invalid_manual_index", e.to_string()))
}

impl Row {
    // Consume the complete enumeration: "Write N ... . M ... . Read back N ... . M ... ."
    // Text outside that layout, including a trailing qualification, is not a match.
    pub(super) fn effect(&self, action: Action, value: u64) -> Option<&str> {
        self.entries(action)?.get(&value).copied()
    }

    pub(super) fn entries(&self, action: Action) -> Option<BTreeMap<u64,&str>> {
        let (_, range) = self.subject.rsplit_once('[')?;
        let (_, body) = self.text.split_once(&format!("[{range}: Write "))?;
        let (write, read) = body.strip_suffix('.')?.split_once(". Read back ")?;
        let mut found = BTreeMap::new();
        for (mode, group) in [(Action::Write, write), (Action::Read, read)] {
            let mut seen = std::collections::BTreeSet::new();
            for entry in group.split(". ") {
                let (number, effect) = entry.split_once(' ')?;
                let n = number.parse::<u64>().ok()?;
                if !seen.insert(n) || effect.is_empty() || effect.contains(['.', '|', ':', ';']) {
                    return None;
                }
                if mode == action {
                    found.insert(n,effect);
                }
            }
        }
        Some(found)
    }
}
