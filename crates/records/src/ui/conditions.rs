//! When something of a form applies. A person writes, for each fact of a case, the values that
//! make it apply. Nothing written means always.

use std::collections::{BTreeMap, BTreeSet};

use traza_cases::{Cases, WorkFilter};
use traza_db::Tx;
use traza_kit::{Error, List, Result, Str};
use traza_web::{Html, html, ui};

use crate::template::{About, Condition, Operator, same};

/// Values that satisfy every rule about one fact.
fn values(when: &[Condition], about: About) -> Vec<&str> {
    let mut rules = when.iter().filter(|rule| rule.field == about);
    let Some(first) = rules.next() else { return Vec::new() };
    let rest: Vec<_> = rules.collect();
    let kept = |value: &&str| {
        rest.iter().all(|rule| rule.values.iter().any(|other| same(other) == same(value)))
    };
    first.values.iter().map(|value| value.as_str()).filter(kept).collect()
}

const fn fact(about: About) -> &'static str {
    match about {
        About::Relationship => "la relación",
        About::Jurisdiction => "el lugar",
        About::Activity => "la actividad",
    }
}

/// `Solo si la relación es proveedor o cliente, y el lugar es Bogotá`
pub(super) fn words(when: &[Condition]) -> Option<String> {
    if when.is_empty() {
        return None;
    }
    let parts: Vec<_> = About::ALL
        .iter()
        .filter(|about| when.iter().any(|rule| rule.field == **about))
        .map(|about| {
            let values = values(when, *about);
            match values.split_last() {
                None => format!("{} cumple dos cosas que se contradicen", fact(*about)),
                Some((last, [])) => format!("{} es {last}", fact(*about)),
                Some((last, rest)) => format!("{} es {} o {last}", fact(*about), rest.join(", ")),
            }
        })
        .collect();
    Some(format!("Solo si {}", parts.join(", y ")))
}

/// What the newest cases of this workspace say about each fact, the most frequent first.
pub(super) struct Known(BTreeMap<&'static str, Vec<String>>);

impl Known {
    pub fn of(tx: &Tx, cases: &Cases) -> Result<Self> {
        let newest = cases.revisions(tx, &WorkFilter::default(), None, 50)?.items;
        let mut known = BTreeMap::new();
        for about in About::ALL {
            let mut seen: BTreeMap<String, (usize, String)> = BTreeMap::new();
            for work in &newest {
                let facts = crate::request::facts(work);
                let value = match about {
                    About::Relationship => facts.relationship.to_string(),
                    About::Jurisdiction => facts.jurisdiction.to_string(),
                    About::Activity => facts.activity.to_string(),
                };
                if !value.is_empty() {
                    seen.entry(same(&value)).or_insert((0, value)).0 += 1;
                }
            }
            let mut found: Vec<_> = seen.into_values().collect();
            found.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
            let found = found.into_iter().map(|(_, value)| value).take(8).collect();
            known.insert(about.as_str(), found);
        }
        Ok(Self(known))
    }

    pub fn values(&self, about: About) -> &[String] {
        self.0.get(about.as_str()).map_or(&[], Vec::as_slice)
    }
}

/// The three lists of values, folded while nothing depends on them.
pub(super) fn editor(when: &[Condition], known: &Known) -> Html {
    let field = |about: About| {
        let hint = match known.values(about) {
            [] => "Uno por línea.".into(),
            seen => format!("Uno por línea. En tus casos se lee {}.", seen.join(", ")),
        };
        ui::textarea(about.as_str(), about.label())
            .value(values(when, about).join("\n"))
            .hint(hint)
            .optional()
    };
    html! {
        details.more open[!when.is_empty()] {
            summary { "Pedirlo solo en algunos casos" }
            div.stack {
                p.muted { "Déjalo vacío para pedirlo siempre. Si escribes algo, se pide cuando el caso dice exactamente lo mismo, sin importar las mayúsculas." }
                @for about in About::ALL { (field(*about)) }
            }
        }
    }
}

/// The rules someone wrote, one text per fact in the order of [`About::ALL`]. Facts that were
/// not touched keep their rules exactly as they were.
pub(super) fn read(prior: &[Condition], written: [&str; 3]) -> Result<List<Condition, 5>> {
    let mut when = Vec::new();
    for (about, text) in About::ALL.iter().zip(written) {
        let mut lines: Vec<_> =
            text.lines().map(str::trim).filter(|line| !line.is_empty()).collect();
        if lines == values(prior, *about) {
            when.extend(prior.iter().filter(|rule| rule.field == *about).cloned());
            continue;
        }
        let mut seen = BTreeSet::new();
        lines.retain(|line| seen.insert(same(line)));
        if lines.is_empty() {
            continue;
        }
        let wrong =
            |code| Error::refused(Some(about.as_str().into()), "REQUEST_VALIDATION_FAILED", code);
        let operator = if lines.len() == 1 { Operator::Equals } else { Operator::In };
        let lines: Vec<_> = lines.iter().map(Str::new).collect::<Result<_, _>>().map_err(wrong)?;
        let values = List::new(lines).map_err(wrong)?;
        when.push(Condition { field: *about, operator, values });
    }
    List::new(when).map_err(|code| Error::refused(None, "REQUEST_VALIDATION_FAILED", code))
}
