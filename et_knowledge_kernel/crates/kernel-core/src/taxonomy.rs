use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};

use crate::{check_text, Error};

/// A human-defined node. `uses` explicitly imports knowledge from the named node.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Node {
    pub id: String,
    pub label: String,
    pub parent: Option<String>,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub uses: Vec<String>,
    #[serde(default, skip_serializing_if="Option::is_none")]
    pub register_feature: Option<RegisterFeature>,
}

/// A host-maintained classification, containing no values or engineering conclusions.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RegisterFeature {
    pub ip: String,
    pub device: String,
    pub groups: Vec<String>,
    pub field: String,
    pub bits: String,
    pub action: String,
}

impl RegisterFeature {
    pub fn subject(&self, group: &str) -> String {
        format!("{}.{}.{}[{}]", self.device, group, self.field.split('.').next().unwrap(), self.bits)
    }
}

#[derive(Debug, Serialize)]
pub struct Candidate<'a> {
    pub node: &'a str,
    pub path: Vec<&'a str>,
    pub matched: Vec<&'a str>,
}

/// A directory-only change. Existing node IDs, source bindings and facts are retained.
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CatalogGroup {
    pub id: String,
    pub label: String,
    pub parent: Option<String>,
    pub children: Vec<String>,
    #[serde(default, skip_serializing_if="Option::is_none")]
    pub register_feature: Option<RegisterFeature>,
}

pub struct Taxonomy {
    nodes: BTreeMap<String, Node>,
    children: BTreeMap<String, Vec<String>>,
    // The chip/IP identities of the seed are independent of later display folders.
    devices: BTreeMap<String, Vec<String>>,
    groups: BTreeSet<String>,
    feature_subjects: BTreeMap<(String,String), (String,String)>,
}

impl Taxonomy {
    pub fn new(nodes: Vec<Node>) -> Result<Self, Error> {
        let mut map = BTreeMap::new();
        for node in nodes {
            check_text("node.id", &node.id)?;
            check_text("node.label", &node.label)?;
            for alias in &node.aliases {
                check_text("node.alias", alias)?;
            }
            if map.contains_key(&node.id) {
                return Err(Error::duplicate("node", &node.id));
            }
            map.insert(node.id.clone(), node);
        }
        let mut children: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for node in map.values() {
            if let Some(parent) = &node.parent {
                children.entry(parent.clone()).or_default().push(node.id.clone());
            }
        }
        let devices = map.values().filter(|n| n.parent.is_none())
            .map(|n| (n.id.clone(), children.get(&n.id).cloned().unwrap_or_default())).collect();
        let mut tree = Self { nodes: map, children, devices, groups: BTreeSet::new(), feature_subjects:BTreeMap::new() };
        for node in tree.nodes.values() {
            let mut seen = BTreeSet::new();
            let mut parent = Some(node);
            while let Some(entry) = parent {
                if !seen.insert(&entry.id) {
                    return Err(Error::invalid(format!("parent cycle at {}", entry.id)));
                }
                parent = entry.parent.as_deref().map(|id| tree.get(id)).transpose()?;
            }
            for reference in &node.uses {
                tree.get(reference)?;
                if reference == &node.id {
                    return Err(Error::invalid(format!("self-reference at {}", node.id)));
                }
            }
            if let Some(f) = &node.register_feature {
                tree.validate_feature(f,node.parent.as_deref())?;
                for g in &f.groups {
                    tree.feature_subjects.insert((f.subject(g),f.action.clone()),(node.id.clone(),g.clone()));
                }
            }
        }
        Ok(tree)
    }

    pub fn get(&self, id: &str) -> Result<&Node, Error> {
        self.nodes.get(id).ok_or_else(|| Error::missing("node", id))
    }

    pub fn feature_for(&self, subject: &str, action: &str) -> Option<(&Node,&str)> {
        self.feature_subjects.get(&(subject.to_owned(),action.to_owned()))
            .map(|(id,group)| (&self.nodes[id],group.as_str()))
    }

    fn validate_feature(&self,f:&RegisterFeature,parent:Option<&str>) -> Result<(),Error> {
        let parent=self.get(parent.unwrap_or(""))?;
        let chip=self.lineage(parent).find(|n| self.devices.contains_key(&n.id));
        let valid_chip=chip.is_some_and(|n| n.id!=f.ip && std::iter::once(&n.label).chain(std::iter::once(&n.id))
            .chain(&n.aliases).any(|name|name.eq_ignore_ascii_case(&f.device)));
        let ident=|s:&str| !s.is_empty() && s.bytes().all(|b|b.is_ascii_alphanumeric() || b==b'_');
        let bits=f.bits.split(':').map(str::parse::<u32>).collect::<Result<Vec<_>,_>>();
        let valid_range=bits.is_ok_and(|b| matches!(b.as_slice(),[_]) || matches!(b.as_slice(),[high,low] if high>=low));
        let mut unique=BTreeSet::new();
        if !valid_chip || !ident(&f.device) || !self.in_scope(parent,&f.ip) || !valid_range
            || f.groups.is_empty() || !matches!(f.action.as_str(),"read"|"write")
            || f.field.split('.').count()!=2 || !f.field.split('.').all(ident)
            || f.groups.iter().any(|g|!ident(g) || !unique.insert(g.to_ascii_uppercase())
                || self.feature_subjects.contains_key(&(f.subject(g),f.action.clone()))) {
            return Err(Error::invalid("invalid or overlapping register feature".into()));
        }
        Ok(())
    }

    pub fn feature_routes(&self, clues: &str) -> Vec<(&Node,&str,Vec<&str>)> {
        if self.feature_subjects.is_empty() { return Vec::new(); }
        let q=clues.to_lowercase();
        let chips=self.named_roots(&q);
        let mut routes=Vec::new();
        for (node,group) in self.feature_subjects.values() {
            let n=&self.nodes[node];
            if !contains_term(&q,group) || (!chips.is_empty() && !self.lineage(n).any(|p| chips.contains(p.id.as_str()))) { continue; }
            let f=n.register_feature.as_ref().unwrap();
            let group_only=q.trim()==group.to_lowercase() || q.trim()==format!("{} {}",f.device,group).to_lowercase();
            if !group_only && !std::iter::once(n.label.as_str()).chain(n.aliases.iter().map(String::as_str))
                .chain(f.field.split('.')).any(|name|contains_term(&q,name)) {continue;}
            let mut path:Vec<_>=self.lineage(n).map(|p| p.label.as_str()).collect();
            path.reverse();
            routes.push((n,group.as_str(),path));
        }
        if chips.is_empty() && routes.iter().map(|(n,_,_)| &n.register_feature.as_ref().unwrap().device)
            .collect::<BTreeSet<_>>().len()>1 {return Vec::new();}
        routes
    }

    pub fn children(&self, id: &str) -> impl Iterator<Item = &Node> {
        self.children.get(id).into_iter().flatten().map(|id| &self.nodes[id])
    }

    pub fn directory_children(&self, parent: Option<&str>) -> Result<Vec<&Node>, Error> {
        match parent {
            Some(id) => {
                self.get(id)?;
                Ok(self.children(id).collect())
            }
            None => Ok(self.nodes.values().filter(|node| node.parent.is_none()).collect()),
        }
    }

    pub fn validate_group(&self, group: &CatalogGroup) -> Result<(), Error> {
        check_text("group.id", &group.id)?;
        check_text("group.label", &group.label)?;
        if self.nodes.contains_key(&group.id) {
            return Err(Error::duplicate("node", &group.id));
        }
        if let Some(parent) = &group.parent {
            self.get(parent)?;
        }
        if let Some(f)=&group.register_feature {
            self.validate_feature(f,group.parent.as_deref())?;
            if !group.children.is_empty() {return Err(Error::invalid("a new register feature must be a leaf".into()));}
        }
        let mut seen = BTreeSet::new();
        for child in &group.children {
            if !seen.insert(child) || self.get(child)?.parent != group.parent {
                return Err(Error::invalid(format!("expected a distinct direct child of the selected parent: {child}")));
            }
        }
        Ok(())
    }

    pub fn insert_group(&mut self, group: CatalogGroup) -> Result<(), Error> {
        self.validate_group(&group)?;
        let CatalogGroup { id, label, parent, mut children, register_feature } = group;
        children.sort();
        if let Some(p) = &parent {
            let siblings = self.children.entry(p.clone()).or_default();
            siblings.retain(|s| children.binary_search(s).is_err());
            siblings.push(id.clone());
            siblings.sort();
        }
        for child in &children {
            self.nodes.get_mut(child).unwrap().parent = Some(id.clone());
        }
        self.groups.insert(id.clone());
        self.children.insert(id.clone(), children);
        if let Some(f)=&register_feature {
            for g in &f.groups {
                self.feature_subjects.insert((f.subject(g),f.action.clone()),(id.clone(),g.clone()));
            }
        }
        self.nodes.insert(id.clone(), Node { id, label, parent, aliases: vec![], uses: vec![], register_feature });
        Ok(())
    }

    /// Which nodes can make an immediate browsing destination worth displaying?
    /// Looking at the folder never promotes a descendant's fact into the folder.
    pub fn browse_scopes<'a>(&'a self, child: &'a Node) -> Vec<&'a str> {
        let mut scopes = Vec::new();
        let mut todo = vec![child];
        while let Some(n) = todo.pop() {
            scopes.push(n.id.as_str());
            scopes.extend(n.uses.iter().map(String::as_str));
            todo.extend(self.children(&n.id));
        }
        scopes
    }

    /// An SVD peripheral must name exactly one IP under exactly one device.
    pub fn device_ip(&self, device: &str, peripheral: &str) -> Option<&Node> {
        let named = |node: &Node, name: &str| {
            std::iter::once(&node.id).chain(std::iter::once(&node.label)).chain(&node.aliases)
                .any(|alias| alias.eq_ignore_ascii_case(name))
        };
        let mut devices = self.devices.iter().filter(|(id, _)| named(&self.nodes[*id], device));
        let (_, members) = devices.next()?;
        if devices.next().is_some() {
            return None;
        }
        let mut ips = members.iter().map(|id| &self.nodes[id]).filter(|n| named(n, peripheral));
        let ip = ips.next()?;
        ips.next().is_none().then_some(ip)
    }

    fn lineage<'a>(&'a self, node: &'a Node) -> impl Iterator<Item = &'a Node> {
        std::iter::successors(Some(node), |n| n.parent.as_ref().map(|id| &self.nodes[id]))
    }

    /// A browsing reference does not transfer ownership of the referenced question.
    pub fn owns_finding_scope(&self, question: &str, device: &str, instance: &str) -> bool {
        let Ok(node) = self.get(question) else { return false };
        if let Some(ip) = self.device_ip(device, instance) {
            return self.in_scope(node, &ip.id);
        }
        self.lineage(node).filter_map(|n| n.register_feature.as_ref()).any(|feature|
            feature.device.eq_ignore_ascii_case(device) && feature.groups.iter().any(|g| g.eq_ignore_ascii_case(instance)))
    }

    pub(crate) fn in_scope(&self, node: &Node, scope: &str) -> bool {
        self.lineage(node).any(|ancestor| ancestor.id == scope)
    }

    pub(crate) fn visible_from(node: &Node, target: &str) -> bool {
        node.id == target || node.uses.iter().any(|reference| reference == target)
    }

    fn named_roots(&self, query: &str) -> BTreeSet<&str> {
        self.devices.keys().map(|id| &self.nodes[id])
            .filter(|n| {
                std::iter::once(&n.id).chain(std::iter::once(&n.label)).chain(&n.aliases)
                    .any(|name| contains_term(query, name))
            })
            .map(|n| n.id.as_str())
            .collect()
    }

    /// Locations to check for current knowledge on a GPIO family query. A descendant
    /// is a separate location: current(port) does not implicitly include its children.
    pub fn gpio_knowledge_candidates(&self, clues: &str) -> Option<Vec<Candidate<'_>>> {
        let query = clues.to_lowercase();
        if !contains_term(&query, "gpio") {
            return None;
        }
        let roots = self.named_roots(&query);
        // A standalone family name can browse every chip. Do not infer a chip
        // for a more specific request that names no known root.
        if roots.is_empty() && query.trim() != "gpio" {
            return Some(Vec::new());
        }
        let named_ports: BTreeSet<_> = gpio_port_tokens(&query).collect();
        let mut candidates = Vec::new();
        for node in self.nodes.values() {
            let mut path: Vec<_> = self.lineage(node).collect();
            path.reverse();
            if !roots.is_empty() && !path.iter().any(|n| roots.contains(n.id.as_str())) {
                continue;
            }
            let port = path.iter().find(|n| !self.groups.contains(&n.id) && !self.devices.contains_key(&n.id) && gpio_port(&n.label));
            if let Some(port) = port {
                if named_ports.is_empty() || named_ports.contains(port.label.to_ascii_lowercase().as_str()) {
                    candidates.push(Candidate {
                        node: &node.id,
                        path: path.iter().map(|n| n.label.as_str()).collect(),
                        matched: vec!["GPIO"],
                    });
                }
            }
        }
        // A family word can describe a pin on a different, explicitly named IP.
        // Keep real port destinations and explicit bank restrictions authoritative.
        if candidates.is_empty() && named_ports.is_empty() && roots.len() == 1 {
            let device = *roots.first()?;
            let members = &self.devices[device];
            if let Ok(explicit) = self.lookup(&query, Some(device), self.nodes.len()) {
                candidates.extend(explicit.into_iter().filter(|c| {
                    members.iter().any(|id| id == c.node)
                        && c.matched.iter().any(|name| !name.eq_ignore_ascii_case("gpio"))
                }));
            }
        }
        candidates.sort_by(|a, b| a.path.len().cmp(&b.path.len()).then(a.node.cmp(b.node)));
        Some(candidates)
    }

    pub fn lookup(
        &self,
        clues: &str,
        scope: Option<&str>,
        limit: usize,
    ) -> Result<Vec<Candidate<'_>>, Error> {
        check_text("clues", clues)?;
        if let Some(id) = scope {
            self.get(id)?;
        }
        let clues = clues.to_lowercase();
        let roots = if scope.is_none() && gpio_port_tokens(&clues).next().is_some() {
            self.named_roots(&clues)
        } else {
            BTreeSet::new()
        };
        let mut ranked = Vec::new();
        for node in self.nodes.values() {
            if scope.is_some_and(|id| !self.in_scope(node, id)) {
                continue;
            }
            let mut lineage: Vec<_> = self.lineage(node).collect();
            lineage.reverse();
            if !roots.is_empty() && !lineage.iter().any(|n| roots.contains(n.id.as_str())) {
                continue;
            }
            let matched = |n: &Node| {
                std::iter::once(&n.label)
                    .chain(&n.aliases)
                    .chain(std::iter::once(&n.id))
                    .any(|term| contains_term(&clues, term))
            };
            let terms: BTreeSet<&str> = std::iter::once(&node.label)
                .chain(&node.aliases)
                .chain(std::iter::once(&node.id))
                .filter(|term| contains_term(&clues, term))
                .map(String::as_str)
                .collect();
            if terms.is_empty() {
                continue;
            }
            let ancestor_matches = lineage[..lineage.len() - 1]
                .iter()
                .filter(|n| matched(n))
                .count();
            ranked.push((
                (terms.len(), ancestor_matches),
                Candidate {
                    node: &node.id,
                    path: lineage.iter().map(|n| n.label.as_str()).collect(),
                    matched: terms.into_iter().collect(),
                },
            ));
        }
        ranked.sort_by(|(a, ca), (b, cb)| b.cmp(a).then(ca.node.cmp(cb.node)));
        Ok(ranked
            .into_iter()
            .take(limit)
            .map(|(_, candidate)| candidate)
            .collect())
    }
}

fn gpio_port(label: &str) -> bool {
    let Some(prefix) = label.get(..4) else { return false };
    let suffix = &label[4..];
    prefix.eq_ignore_ascii_case("gpio") && !suffix.is_empty()
        && ((suffix.len() == 1 && suffix.as_bytes()[0].is_ascii_alphabetic())
            || suffix.bytes().all(|c| c.is_ascii_digit()))
}

fn gpio_port_tokens(query: &str) -> impl Iterator<Item = &str> {
    query.split(|c: char| !c.is_ascii_alphanumeric() && c != '_').filter(|word| gpio_port(word))
}

// Keep ASCII identifiers intact (RXWM is not RXWM2), including in mixed Chinese text.
fn contains_term(text: &str, term: &str) -> bool {
    let term = term.to_lowercase();
    let ascii_word = |c: char| c.is_ascii_alphanumeric() || c == '_';
    text.match_indices(&term).any(|(start, _)| {
        let before = text[..start].chars().next_back();
        let after = text[start + term.len()..].chars().next();
        !(term.starts_with(ascii_word) && before.is_some_and(ascii_word)
            || term.ends_with(ascii_word) && after.is_some_and(ascii_word))
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn node(id: &str, label: &str, parent: Option<&str>) -> Node {
        Node { id: id.into(), label: label.into(), parent: parent.map(str::to_owned),
               aliases: vec![], uses: vec![], register_feature:None }
    }

    #[test]
    fn inserted_folders_preserve_device_scope_and_deep_browsing() {
        let mut tree = Taxonomy::new(vec![
            node("a", "ET6801", None), node("b", "ET6802", None),
            node("ip-1", "GPIOA", Some("a")), node("ip-2", "GPIOA", Some("b")),
            node("f", "读回", Some("ip-1"))
        ]).unwrap();
        for (id, label, parent, children) in [
            ("all", "芯片", None, vec!["a", "b"]),
            ("digital", "数字外设", Some("a"), vec!["ip-1"]),
            ("irq", "中断", Some("ip-1"), vec!["f"])
        ] {
            tree.insert_group(CatalogGroup { id:id.into(), label:label.into(),register_feature:None,
                parent:parent.map(str::to_owned), children:children.into_iter().map(str::to_owned).collect() }).unwrap();
        }
        assert_eq!(tree.directory_children(None).unwrap()[0].id, "all");
        assert_eq!(tree.device_ip("ET6801","GPIOA").unwrap().id, "ip-1");
        assert_eq!(tree.device_ip("ET6802","GPIOA").unwrap().id, "ip-2");
        assert!(tree.device_ip("芯片","GPIOA").is_none());
        let candidates = tree.gpio_knowledge_candidates("ET6801 GPIO 读回").unwrap();
        assert!(candidates.iter().any(|c| c.node == "f"));
        assert!(candidates.iter().all(|c| !c.path.contains(&"ET6802")));
        // Every stop on the way to a feature-only fact remains discoverable.
        for id in ["a","digital","ip-1","irq"] {
            assert!(tree.browse_scopes(tree.get(id).unwrap()).contains(&"f"));
        }
    }
}
