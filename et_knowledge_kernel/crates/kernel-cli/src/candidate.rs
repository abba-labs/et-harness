//! Wire representation of an Agent's interpretation. The host owns the source facts.
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Action {
    Read,
    Write,
}

#[derive(Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RegisterFact {
    pub subject: String,
    pub action: Action,
    pub value: u64,
    pub effect: String,
    pub conditions: BTreeSet<String>,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RegisteredFact {
    pub fact: RegisterFact,
    pub evidence: String,
    /// Human-readable controlled effect in a contribution line. Older policies use the effect ID.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub effect_label: Option<String>,
}

#[derive(PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Coverage {
    Complete,
    Partial,
    Uncertain,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Anchors {
    pub action: String,
    pub value: String,
    pub effect: String,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Candidate {
    pub coverage: Coverage,
    pub fact: Option<RegisterFact>,
    pub anchors: Option<Anchors>,
}

/// Independent interpretation of the whole original. Polarity applies to the
/// technical effect, not to incidental negative wording (e.g. unknown direction).
#[derive(PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Polarity {
    Affirmed,
    Denied,
    Uncertain,
}

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Reading {
    pub polarity: Polarity,
    pub coverage: Coverage,
    pub fact: Option<RegisterFact>,
    pub basis: String,
}

#[cfg(feature = "postgres")]
impl Reading {
    pub fn disagreement(&self, expected: &RegisterFact) -> Option<&'static str> {
        if self.polarity == Polarity::Denied {
            return Some("reading_denies_effect");
        }
        if self.polarity != Polarity::Affirmed || self.coverage != Coverage::Complete {
            return Some("reading_incomplete_or_uncertain");
        }
        let Some(fact) = &self.fact else {
            return Some("reading_missing_fact");
        };
        if fact.conditions != expected.conditions {
            return Some("reading_conditions_differ");
        }
        (fact != expected).then_some("reading_fact_differs")
    }
}

#[cfg(feature = "postgres")]
impl RegisteredFact {
    pub fn valid(&self, quote: &str) -> bool {
        !self.fact.subject.trim().is_empty()
            && !self.fact.effect.trim().is_empty()
            && self.effect_label.as_ref().is_none_or(|s| !s.trim().is_empty() && s.trim() == s && !s.contains('|'))
            && self.fact.conditions.iter().all(|s| !s.trim().is_empty())
            && !self.evidence.trim().is_empty()
            && quote.contains(&self.evidence)
    }
}

#[cfg(feature = "postgres")]
fn numeral(text: &str) -> Option<u64> {
    let text = text.trim();
    match text {
        "一" => Some(1),
        "零" | "〇" => Some(0),
        _ if text.starts_with("0x") => u64::from_str_radix(&text[2..], 16).ok(),
        _ if text.starts_with("0b") => u64::from_str_radix(&text[2..], 2).ok(),
        _ => text.parse().ok(),
    }
}

#[cfg(feature = "postgres")]
const ACTION_LITERALS: &[(&str, Action)] = &[
    ("读回", Action::Read),
    ("读到", Action::Read),
    ("读", Action::Read),
    ("读取", Action::Read),
    ("read", Action::Read),
    ("写入", Action::Write),
    ("写", Action::Write),
    ("write", Action::Write),
];

/// An explicit action anchor or a literal operation followed by a number can veto a match.
/// Absence of a literal pair is not positive evidence for an interpretation.
#[cfg(feature = "postgres")]
fn contradicts_literal(raw: &str, anchor: &str, fact: &RegisterFact) -> bool {
    let lower = raw.to_ascii_lowercase();
    for &(term, action) in ACTION_LITERALS {
        if term.eq_ignore_ascii_case(anchor.trim()) && action != fact.action {
            return true;
        }
        for (i, _) in lower.match_indices(term) {
            if term.is_ascii()
                && lower[..i].ends_with(|c: char| c.is_ascii_alphanumeric() || c == '_')
            {
                continue;
            }
            let rest = lower[i + term.len()..].trim_start();
            let rest = rest.strip_prefix('为').unwrap_or(rest).trim_start();
            let end = rest
                .find(|c: char| !c.is_ascii_alphanumeric() && c != '_')
                .unwrap_or(rest.len());
            if let Some(value) = numeral(&rest[..end]) {
                if action != fact.action || value != fact.value {
                    return true;
                }
            }
        }
    }
    false
}

#[cfg(feature = "postgres")]
impl Candidate {
    pub fn grounded_fact(&self, raw: &str) -> Result<&RegisterFact, &'static str> {
        if self.coverage != Coverage::Complete {
            return Err("incomplete_interpretation");
        }
        let fact = self.fact.as_ref().ok_or("missing_candidate_fact")?;
        let spans = self.anchors.as_ref().ok_or("missing_raw_anchors")?;
        if [&spans.action, &spans.value, &spans.effect]
            .iter()
            .any(|s| s.trim().is_empty() || !raw.contains(s.as_str()))
        {
            return Err("invalid_raw_anchor");
        }
        if numeral(&spans.value).is_some_and(|n| n != fact.value)
            || contradicts_literal(raw, &spans.action, fact)
        {
            return Err("raw_literal_mismatch");
        }
        Ok(fact)
    }
}
