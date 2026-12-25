//! What changed between two readings of the same lists.
//!
//! Something is only called removed when both readings were complete and looked for the same
//! company in the same way. Anything else that is missing is unknown.

use std::collections::{BTreeMap, BTreeSet};

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_kit::{choice, digest};

use crate::refresh::{Collection, Observation};

choice! {
    /// What makes two readings different.
    pub enum Kind {
        Evidence = "evidence" => "Lo que dicen las listas",
        Policy = "policy" => "La política del caso",
        Scope = "source_scope" => "Las listas o la forma de comparar",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Difference {
    pub kind: Kind,
    pub added: Vec<String>,
    pub changed: Vec<String>,
    pub removed: Vec<String>,
    pub unknown: Vec<String>,
}

impl Difference {
    pub fn between(before: &Observation, after: &Observation) -> Self {
        let mut out = Self {
            kind: if before.policy_version == after.policy_version {
                Kind::Evidence
            } else {
                Kind::Policy
            },
            added: Vec::new(),
            changed: Vec::new(),
            removed: Vec::new(),
            unknown: Vec::new(),
        };
        let (old, new) = (by_source(before), by_source(after));
        let sources: BTreeSet<&str> = old.keys().chain(new.keys()).copied().collect();
        for source in sources {
            match (old.get(source), new.get(source)) {
                (Some(old), Some(new)) if old.comparison_key == new.comparison_key => {
                    out.compare(source, old, new);
                }
                _ => {
                    out.unknown.push(source.to_owned());
                    if out.kind == Kind::Evidence {
                        out.kind = Kind::Scope;
                    }
                }
            }
        }
        out
    }

    fn compare(&mut self, source: &str, old: &Collection, new: &Collection) {
        let name = |key: &String| format!("{source}:{key}");
        if !new.accepted {
            self.unknown.push(source.to_owned());
            return;
        }
        if !old.accepted {
            // Nobody knows since when, but this is the first time that somebody can be told.
            self.added.extend(new.records.keys().map(name));
            if new.records.is_empty() {
                self.unknown.push(source.to_owned());
            }
            return;
        }
        for (key, digest) in &new.records {
            match old.records.get(key) {
                None => self.added.push(name(key)),
                Some(before) if before != digest => self.changed.push(name(key)),
                Some(_) => {}
            }
        }
        let gone = old.records.keys().filter(|key| !new.records.contains_key(*key)).map(name);
        if old.complete && new.complete {
            self.removed.extend(gone);
        } else {
            self.unknown.extend(gone);
        }
    }

    /// Whether somebody has to look at it.
    pub fn matters(&self) -> bool {
        self.kind != Kind::Evidence
            || !(self.added.is_empty() && self.changed.is_empty() && self.removed.is_empty())
    }

    /// The same change found again has the same digest, whenever it was read.
    pub fn digest(&self, before: &Observation, after: &Observation) -> String {
        let side = |observation: &Observation| -> Vec<Value> {
            let sources = by_source(observation).into_values();
            sources
                .map(|item| {
                    json!({
                        "source": item.source_identity,
                        "scope": item.comparison_key,
                        "records": item.records,
                    })
                })
                .collect()
        };
        digest(&json!({
            "before_policy": before.policy_version,
            "after_policy": after.policy_version,
            "before": side(before),
            "after": side(after),
            "differences": self,
        }))
    }
}

fn by_source(observation: &Observation) -> BTreeMap<&str, &Collection> {
    let sources = observation.collections.iter();
    sources.map(|item| (item.source_identity.as_str(), item)).collect()
}
