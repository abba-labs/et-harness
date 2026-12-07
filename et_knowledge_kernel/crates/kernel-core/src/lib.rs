//! In-memory knowledge intake. The caller supplies semantic judgments.
//! A proposal never changes the observation or the proposal it refers to.
mod taxonomy;

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::fmt;
pub use taxonomy::{Candidate, CatalogGroup, Node, Taxonomy};

#[derive(Debug, Serialize)]
pub struct Error {
    pub code: &'static str,
    pub message: String,
}

impl Error {
    fn invalid(message: String) -> Self {
        Self {
            code: "invalid_input",
            message,
        }
    }
    fn missing(kind: &str, id: &str) -> Self {
        Self {
            code: "not_found",
            message: format!("unknown {kind}: {id}"),
        }
    }
    fn duplicate(kind: &str, id: &str) -> Self {
        Self {
            code: "id_conflict",
            message: format!("{kind} ID already in use: {id}"),
        }
    }
}
impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.message)
    }
}
impl std::error::Error for Error {}

fn check_text(field: &str, text: &str) -> Result<(), Error> {
    if text.trim().is_empty() {
        Err(Error::invalid(format!("empty {field}")))
    } else {
        Ok(())
    }
}

/// One excerpt, with a locator in the original source. Scope may initially be unknown.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    pub id: String,
    pub source_ref: String,
    pub text: String,
    pub scope: Option<String>,
    /// Verbatim surroundings such as a function signature, section heading or column name.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub source_context: Option<String>,
}

impl Observation {
    pub fn lookup_clues(&self, clues: &str) -> String {
        format!(
            "{}\n{}\n{clues}",
            self.text,
            self.source_context.as_deref().unwrap_or_default()
        )
    }
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Relation {
    Same,
    Supplements,
    Conflicts,
    Related,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Link {
    pub relation: Relation,
    pub target: String,
    pub reason: String,
}

/// An agent's interpretation, carrying verbatim supporting text. Always a proposal.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Proposal {
    pub id: String,
    pub observation: String,
    pub node: String,
    pub claim: String,
    pub quote: String,
    pub link: Option<Link>,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Receipt {
    Created,
    AlreadyPresent,
}

#[derive(Debug, Serialize)]
pub struct SourcedProposal<'a> {
    pub proposal: &'a Proposal,
    pub source_ref: &'a str,
}

#[derive(Debug, Serialize)]
pub struct Context<'a> {
    pub node: &'a Node,
    pub proposals: Vec<SourcedProposal<'a>>,
}

#[derive(Debug, Serialize)]
pub struct ObservationView<'a> {
    pub observation: &'a Observation,
    pub proposals: Vec<&'a Proposal>,
}

pub struct Kernel {
    taxonomy: Taxonomy,
    observations: BTreeMap<String, Observation>,
    proposals: BTreeMap<String, Proposal>,
}

impl Taxonomy {
    pub fn validate_observation(&self, item: &Observation) -> Result<(), Error> {
        check_text("id", &item.id)?;
        check_text("source_ref", &item.source_ref)?;
        check_text("text", &item.text)?;
        if let Some(scope) = &item.scope {
            self.get(scope)?;
        }
        Ok(())
    }

    pub fn validate_proposal(
        &self,
        proposal: &Proposal,
        item: &Observation,
        target: Option<&Proposal>,
    ) -> Result<(), Error> {
        check_text("id", &proposal.id)?;
        check_text("claim", &proposal.claim)?;
        check_text("quote", &proposal.quote)?;
        let node = self.get(&proposal.node)?;
        if item
            .scope
            .as_ref()
            .is_some_and(|scope| !self.in_scope(node, scope))
        {
            return Err(Error::invalid("node outside observation scope".into()));
        }
        if !item.text.contains(&proposal.quote) {
            return Err(Error::invalid(
                "quote does not occur in original observation".into(),
            ));
        }
        if let Some(link) = &proposal.link {
            check_text("link.reason", &link.reason)?;
            let target = target.ok_or_else(|| Error::missing("proposal", &link.target))?;
            if !Taxonomy::visible_from(node, &target.node) {
                return Err(Error::invalid(
                    "target outside selected node and its shared references".into(),
                ));
            }
        }
        Ok(())
    }
}

impl Kernel {
    pub fn new(nodes: Vec<Node>) -> Result<Self, Error> {
        Ok(Self {
            taxonomy: Taxonomy::new(nodes)?,
            observations: BTreeMap::new(),
            proposals: BTreeMap::new(),
        })
    }

    pub fn observe(&mut self, item: Observation) -> Result<Receipt, Error> {
        self.taxonomy.validate_observation(&item)?;
        insert_once(&mut self.observations, "observation", item.id.clone(), item)
    }

    fn observation(&self, id: &str) -> Result<&Observation, Error> {
        self.observations
            .get(id)
            .ok_or_else(|| Error::missing("observation", id))
    }

    /// With an observation, use its original words and scope alongside the caller's clues.
    pub fn lookup(
        &self,
        observation: Option<&str>,
        clues: &str,
        limit: usize,
    ) -> Result<Vec<Candidate<'_>>, Error> {
        match observation {
            Some(id) => {
                let item = self.observation(id)?;
                self.taxonomy
                    .lookup(&item.lookup_clues(clues), item.scope.as_deref(), limit)
            }
            None => self.taxonomy.lookup(clues, None, limit),
        }
    }

    pub fn submit(&mut self, proposal: Proposal) -> Result<Receipt, Error> {
        let item = self.observation(&proposal.observation)?;
        let target = proposal
            .link
            .as_ref()
            .and_then(|link| self.proposals.get(&link.target));
        self.taxonomy.validate_proposal(&proposal, item, target)?;
        insert_once(
            &mut self.proposals,
            "proposal",
            proposal.id.clone(),
            proposal,
        )
    }

    /// Derive visible context from this exact node and its explicitly shared nodes.
    pub fn context(&self, id: &str) -> Result<Context<'_>, Error> {
        let node = self.taxonomy.get(id)?;
        let proposals = self
            .proposals
            .values()
            .filter(|p| Taxonomy::visible_from(node, &p.node))
            .map(|proposal| SourcedProposal {
                source_ref: &self.observations[&proposal.observation].source_ref,
                proposal,
            })
            .collect();
        Ok(Context { node, proposals })
    }

    pub fn inspect(&self, id: &str) -> Result<ObservationView<'_>, Error> {
        Ok(ObservationView {
            observation: self.observation(id)?,
            proposals: self
                .proposals
                .values()
                .filter(|p| p.observation == id)
                .collect(),
        })
    }
}

fn insert_once<T: Eq>(
    map: &mut BTreeMap<String, T>,
    kind: &str,
    id: String,
    item: T,
) -> Result<Receipt, Error> {
    if let Some(prior) = map.get(&id) {
        return if prior == &item {
            Ok(Receipt::AlreadyPresent)
        } else {
            Err(Error::duplicate(kind, &id))
        };
    }
    map.insert(id, item);
    Ok(Receipt::Created)
}
