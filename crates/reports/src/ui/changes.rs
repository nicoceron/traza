//! What is not the same in two reports, thing by thing.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;
use traza_cases::work::Evidence;
use traza_db::Names;
use traza_web::{Html, html};

use super::said::{Said, shown};
use crate::{
    issued::Field,
    paper::{self, words},
};

/// One thing that changed. It has no `before` when it is new and no `after` when it is gone.
pub(super) struct Change {
    pub what: String,
    pub before: Option<Html>,
    pub after: Option<Html>,
}

pub(super) struct Part {
    pub name: String,
    pub changes: Vec<Change>,
}

pub(super) struct Comparison {
    /// Parts with changes, in the order a report tells them.
    pub parts: Vec<Part>,
    /// How many parts say the same.
    pub same: usize,
}

/// Order of the parts. Those that share a beginning are read as one.
const ORDER: [(&str, Option<&str>); 12] = [
    ("scope.", Some("Pregunta y alcance")),
    ("decision", None),
    ("owner", None),
    ("checks", None),
    ("qualification", None),
    ("shortlist", None),
    ("commercial_assessments", None),
    ("relationship_assertions", None),
    ("renewal_reviews", None),
    ("evidence:", Some("Evidencia")),
    ("tasks", None),
    ("note", None),
];

pub(super) fn between(before: &[Field], after: &[Field], names: &Names) -> Comparison {
    let said = Said::new(names, before.iter().chain(after));
    let find = |fields: &'_ [Field], id: &str| fields.iter().position(|field| field.field_id == id);
    let ids: BTreeSet<&str> =
        before.iter().chain(after).map(|field| field.field_id.as_str()).collect();
    let mut parts: BTreeMap<usize, Part> = BTreeMap::new();
    for id in ids {
        let old = find(before, id).map(|place| &before[place]);
        let new = find(after, id).map(|place| &after[place]);
        let Some(field) = new.or(old) else { continue };
        let place = ORDER.iter().position(|(start, _)| id.starts_with(start));
        let place = place.unwrap_or(ORDER.len());
        let name = ORDER.get(place).and_then(|(_, name)| *name).unwrap_or(&field.label);
        let part =
            parts.entry(place).or_insert_with(|| Part { name: name.into(), changes: vec![] });
        if old.map(|field| &field.value) != new.map(|field| &field.value) {
            part.changes.extend(changes(&said, field, old, new));
        }
    }
    let all = parts.len();
    let parts: Vec<Part> = parts.into_values().filter(|part| !part.changes.is_empty()).collect();
    Comparison { same: all - parts.len(), parts }
}

fn changes(said: &Said, field: &Field, old: Option<&Field>, new: Option<&Field>) -> Vec<Change> {
    let whole = |tell: &dyn Fn(&Value) -> Html| Change {
        what: field.label.clone(),
        before: old.map(|field| tell(&field.value)),
        after: new.map(|field| tell(&field.value)),
    };
    let id = field.field_id.as_str();
    if id.starts_with("evidence:") {
        let source = |value: &Value| {
            let item: Option<Evidence> = serde_json::from_value(value.clone()).ok();
            html! { (item.map_or_else(|| "Está en el caso".into(), |item| paper::source(&item))) }
        };
        return vec![whole(&source)];
    }
    let name = id.strip_prefix("scope.").unwrap_or(id);
    let (Some(old), Some(new)) = (old, new) else {
        return vec![whole(&|value| said.record(value))];
    };
    let mut all = Vec::new();
    values(said, "", name, (&old.value, &new.value), &mut all);
    if all.is_empty() {
        all.push(Change {
            what: "Un dato que solo usa Traza".into(),
            before: Some(html! { "Era otro" }),
            after: Some(html! { "Cambió" }),
        });
    }
    all
}

/// Follows two values down to what a person would call one thing.
fn values(said: &Said, of: &str, name: &str, pair: (&Value, &Value), all: &mut Vec<Change>) {
    match pair {
        (Value::Object(old), Value::Object(new)) => {
            let names: BTreeSet<&String> = old.keys().chain(new.keys()).collect();
            for name in names.into_iter().filter(|name| shown(name)) {
                let pair =
                    (old.get(name).unwrap_or(&Value::Null), new.get(name).unwrap_or(&Value::Null));
                if pair.0 != pair.1 {
                    values(said, of, name, pair, all);
                }
            }
        }
        (Value::Array(old), Value::Array(new))
            if name != "citations" && old.iter().chain(new).any(Value::is_object) =>
        {
            records(said, name, (old, new), all);
        }
        (old, new) => {
            let tell = |value| said.value(name, value);
            let tell = |value| html! { (tell(value).unwrap_or_else(|| "Sin registrar".into())) };
            all.push(Change {
                what: titled(of, &words::label(name)),
                before: Some(tell(old)),
                after: Some(tell(new)),
            });
        }
    }
}

/// Pairs the records of two lists by who they are, not by their place.
fn records(said: &Said, kind: &str, (old, new): (&[Value], &[Value]), all: &mut Vec<Change>) {
    for item in old {
        match new.iter().find(|other| key(other) == key(item)) {
            Some(now) if now == item => {}
            Some(now) => values(said, &said.name(now), kind, (item, now), all),
            None => {
                all.push(Change {
                    what: said.name(item),
                    before: Some(said.record(item)),
                    after: None,
                });
            }
        }
    }
    for item in new.iter().filter(|item| !old.iter().any(|other| key(other) == key(item))) {
        all.push(Change { what: said.name(item), before: None, after: Some(said.record(item)) });
    }
}

fn key(item: &Value) -> String {
    const KEYS: [&str; 7] =
        ["task_id", "check_id", "assertion_id", "assessment_id", "option", "evidence_id", "sha256"];
    let named = KEYS.iter().find_map(|key| item.get(*key)?.as_str());
    named.map_or_else(|| item.to_string(), str::to_owned)
}

/// `Lista OFAC SDN, revisión`.
fn titled(of: &str, name: &str) -> String {
    if of.is_empty() { name.into() } else { format!("{of}, {}", name.to_lowercase()) }
}
