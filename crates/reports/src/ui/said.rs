//! Values of a report in words, with the names of people and of what supports the case.

use std::collections::HashMap;

use serde::de::DeserializeOwned;
use serde_json::Value;
use traza_cases::{
    relationship::Relation,
    ui::words as marks,
    work::{Evidence, ReviewCheck, Task},
};
use traza_db::Names;
use traza_kit::{fmt, text::excerpt};
use traza_web::{Html, html};

use crate::{
    issued::Field,
    paper::{self, words},
};

pub(super) struct Said<'a> {
    names: &'a Names,
    titles: HashMap<String, String>,
}

impl<'a> Said<'a> {
    pub fn new(names: &'a Names, fields: impl IntoIterator<Item = &'a Field>) -> Self {
        let kept = fields.into_iter().filter_map(|field| read::<Evidence>(&field.value));
        let titles = kept.map(|item| (item.evidence_id.to_string(), item.title()));
        Self { names, titles: titles.collect() }
    }

    fn title(&self, id: &str) -> String {
        self.titles.get(id).cloned().unwrap_or_else(|| "Una evidencia del caso".into())
    }

    /// One value as a reader expects it. Nothing when nobody wrote it.
    pub fn value(&self, name: &str, value: &Value) -> Option<String> {
        let id = value.as_str();
        match name {
            "owner" | "assessed_by" | "reviewed_by" => id.map(|id| self.names.of(id).to_owned()),
            "evidence_id" | "selected_id" | "candidate_evidence_id" => id.map(|id| self.title(id)),
            "evidence_ids" => {
                let ids = value.as_array()?.iter().filter_map(Value::as_str);
                Some(ids.map(|id| self.title(id)).collect::<Vec<_>>().join(", "))
                    .filter(|names| !names.is_empty())
            }
            "citations" => {
                value.as_array().map(|all| fmt::count(all.len() as i64, "cita", "citas"))
            }
            "policy_version" => id.map(edition),
            "commercial_context" => words::plain("buyer_channel", value.get("buyer_channel")?),
            _ if words::flat(value) => words::plain(name, value),
            _ => Some(words::text(value)),
        }
    }

    /// What one record of a list is called.
    pub fn name(&self, item: &Value) -> String {
        const PLACES: [&str; 5] =
            ["/title", "/label", "/option", "/requirement", "/preview/proof/row/buyer_name"];
        let text = |place: &str| item.pointer(place).and_then(Value::as_str);
        let written = PLACES.into_iter().find_map(text).map(|name| excerpt(name, 200));
        let supported = || text("/evidence_id").map(|id| self.title(id));
        let linked = || Some(Relation::parse(text("/terms/relation")?)?.label().to_owned());
        written.or_else(supported).or_else(linked).unwrap_or_else(|| "Un registro".into())
    }

    /// One whole record of a list, short enough to sit beside another one.
    pub fn record(&self, item: &Value) -> Html {
        if let Some(task) = read::<Task>(item) {
            return html! { (task.status.label()) ". " (paper::charge(&task, self.names)) };
        }
        if let Some(check) = read::<ReviewCheck>(item) {
            return html! { (paper::result(&check)) br; (marks::review(check.review)) };
        }
        let fields = item.as_object().into_iter().flatten();
        let fields = fields.filter(|(name, value)| shown(name) && words::flat(value));
        let fields: Vec<_> = fields
            .filter(|(name, _)| {
                !["title", "label", "option", "requirement"].contains(&name.as_str())
            })
            .filter_map(|(name, value)| Some((words::label(name), self.value(name, value)?)))
            .collect();
        html! { @for (name, value) in fields { small { (name) } (value) } }
    }
}

/// Whether a reader has any use for a value with this name.
pub(super) fn shown(name: &str) -> bool {
    let machine = name.contains("sha256") || name.ends_with("_id") || name.ends_with("_at");
    let useful = ["evidence_id", "selected_id", "candidate_evidence_id"].contains(&name);
    !["schema_version", "version", "material_authors", "updated_by"].contains(&name)
        && (useful || !machine)
}

fn read<T: DeserializeOwned>(value: &Value) -> Option<T> {
    serde_json::from_value(value.clone()).ok()
}

/// `policy_1@2:digest` names the second version of a policy. Older cases have a text here.
fn edition(id: &str) -> String {
    let number = id.split_once('@').and_then(|(_, rest)| rest.split(':').next());
    match number.filter(|number| number.bytes().all(|byte| byte.is_ascii_digit())) {
        Some(number) if !number.is_empty() => format!("Versión {number}"),
        _ => id.into(),
    }
}
