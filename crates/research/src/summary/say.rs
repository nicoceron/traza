//! The sentences of a summary. They only say what a reader can open and check.

use std::collections::BTreeSet;

use traza_kit::{fmt, text::together};

use super::{CITED, Claim};
use crate::{
    capability::{Capability, Want},
    observe::{Kind, Observation},
    plan::Step,
    step::survey,
    words::{amount, figure},
};

/// Things named one by one under a total.
const NAMED: usize = 3;
/// Longest description that still reads inside a sentence.
const PHRASE: usize = 160;

struct Said<'a> {
    step: &'a Step,
    claims: Vec<Claim>,
}

impl Said<'_> {
    fn say(&mut self, text: String, cited: &[&Observation]) {
        self.tie(text, cited, Vec::new());
    }

    fn tie(&mut self, text: String, cited: &[&Observation], relations: Vec<String>) {
        let cited = cited.iter().take(CITED);
        self.claims.push(Claim {
            claim_id: format!("{}-c{}", self.step.step_id, self.claims.len() + 1),
            step_id: self.step.step_id.clone(),
            text: text.chars().take(600).collect(),
            observation_ids: cited.map(|item| item.observation_id.clone()).collect(),
            relations,
        });
    }
}

pub fn sentences(step: &Step, items: &[&Observation]) -> Vec<Claim> {
    let mut said = Said { step, claims: Vec::new() };
    let Some((first, rest)) = items.split_first() else { return said.claims };
    match step.capability_id {
        Capability::Directory => directory(&mut said, first, rest),
        Capability::Screening => screening(&mut said, items),
        Capability::Purchases if step.text("supplier").is_some() => {
            supplier(&mut said, first, rest);
        }
        Capability::Purchases => purchases(&mut said, first, rest),
        Capability::Sector => sector(&mut said, step, rest),
        Capability::Survey => surveys(&mut said, rest),
        Capability::Comparison => comparison(&mut said, items),
    }
    said.claims
}

fn count(item: &Observation, field: &str) -> Option<i64> {
    item.number(field)?.try_into().ok()
}

fn directory(said: &mut Said, first: &Observation, rest: &[&Observation]) {
    let (Some(found), Some(query)) = (count(first, "company_count"), first.value("query")) else {
        return;
    };
    if found == 0 {
        let text =
            format!("Ninguna empresa coincide con «{query}» en los directorios que se leyeron.");
        return said.say(text, &[first]);
    }
    if found > 1 {
        let more = first.value("truncated") == Some("true");
        let hay = if more { "Hay más de" } else { "Hay" };
        let text =
            format!("{hay} {found} empresas que coinciden con «{query}». Tú decides cuál es.");
        said.say(text, &[first]);
    }
    let number =
        |item: &Observation| item.entity.as_ref().and_then(|entity| entity.identifier.clone());
    let mut told = BTreeSet::new();
    for item in rest {
        let Some(nit) = number(item).filter(|nit| !told.contains(nit)) else { continue };
        if told.len() == NAMED {
            break;
        }
        let same: Vec<&Observation> =
            rest.iter().copied().filter(|other| number(other).as_deref() == Some(&*nit)).collect();
        let first_of = |field: &str| same.iter().find_map(|item| item.value(field));
        // The registry writes its names in capitals. Another directory reads better.
        let calm = same.iter().find(|item| item.label.chars().any(char::is_lowercase));
        let name = &calm.unwrap_or(item).label;
        let place = first_of("place").map(|place| format!(" y está en «{place}»"));
        let place = place.unwrap_or_default();
        said.say(format!("«{name}» tiene el NIT «{nit}»{place}."), &same);
        told.insert(nit);
    }
}

fn screening(said: &mut Said, items: &[&Observation]) {
    let records = |list: &str| -> Vec<&Observation> {
        let of_list = |item: &&&Observation| {
            item.kind == Kind::ListRecord && item.value("list") == Some(list)
        };
        items.iter().filter(of_list).copied().collect()
    };
    let mut clear = Vec::new();
    for item in items.iter().filter(|item| item.kind == Kind::ListCheck) {
        let hits = count(item, "candidate_count").unwrap_or_default();
        match item.value("status") {
            Some("matched" | "partial") if hits > 0 => {
                let list = &item.label;
                let text = match (hits, records(list).as_slice()) {
                    (1, [record]) => {
                        let text = format!(
                            "En «{list}» hay un registro que podría ser la empresa, «{}».",
                            record.label
                        );
                        said.say(text, &[item, record]);
                        continue;
                    }
                    (1, _) => format!("En «{list}» hay un registro que podría ser la empresa."),
                    _ => format!("En «{list}» hay {hits} registros que podrían ser la empresa."),
                };
                said.say(text, &[item]);
            }
            Some("no_name_candidate") => clear.push(*item),
            _ => {}
        }
    }
    if !clear.is_empty() {
        let names: Vec<String> = clear.iter().map(|item| format!("«{}»", item.label)).collect();
        said.say(format!("No aparece en {}.", together(&names, "ni en")), &clear);
    }
}

fn purchases(said: &mut Said, first: &Observation, rest: &[&Observation]) {
    let (Some(found), Some(query), Some(year)) =
        (count(first, "returned_count"), first.value("query"), count(first, "year"))
    else {
        return;
    };
    let (one, many, verb) = match first.value("stage") {
        Some("plans") => ("un plan de compra", "planes de compra", "planea comprar"),
        Some("processes") => ("un proceso", "procesos", "publicó un proceso para"),
        _ => ("un contrato", "contratos", "firmó un contrato para"),
    };
    let place = first.geography.as_ref().map(|place| format!(" en «{}»", place.name));
    let place = place.unwrap_or_default();
    let more = first.value("truncated") == Some("true");
    let text = match found {
        0 => format!("SECOP II no tiene {many} de {year} con «{query}»{place}."),
        1 => format!("SECOP II tiene {one} de {year} con «{query}»{place}."),
        _ if more => {
            format!("SECOP II tiene más de {found} {many} de {year} con «{query}»{place}.")
        }
        _ => format!("SECOP II tiene {found} {many} de {year} con «{query}»{place}."),
    };
    said.say(text, &[first]);
    bought(said, rest, verb);
}

/// Names a few buyers and what each one buys, with the record that says so.
fn bought(said: &mut Said, records: &[&Observation], verb: &str) {
    let mut seen: Vec<&str> = Vec::new();
    for item in records {
        let Some(relation) = &item.relation else { continue };
        if seen.len() == NAMED || seen.contains(&relation.source_key.as_str()) {
            continue;
        }
        seen.push(&relation.source_key);
        let short = |text: &&str| text.chars().count() <= PHRASE && !text.contains(['«', '»']);
        let buyer = &relation.source_label;
        let text = match item.value("description").filter(short) {
            Some(what) => format!("«{buyer}» {verb} «{what}»."),
            None => format!("«{buyer}» es quien compra en «{}».", relation.target_label),
        };
        said.tie(text, &[item], vec![relation.key()]);
    }
}

fn supplier(said: &mut Said, first: &Observation, rest: &[&Observation]) {
    let (Some(found), Some(year), Some(nit)) =
        (count(first, "returned_count"), count(first, "year"), first.value("query"))
    else {
        return;
    };
    let priced = count(first, "priced").unwrap_or_default();
    let value = first.number("value_cop").map(fmt::cop).unwrap_or_default();
    let who = format!("La empresa con NIT «{nit}»");
    let text = match (found, count(first, "accounts")) {
        (0, Some(0)) => format!("{who} no tiene cuenta de proveedor en SECOP II."),
        (0, _) => format!("{who} no firmó contratos en SECOP II en {year}."),
        (1, _) if priced == 1 => {
            format!("{who} firmó un contrato con el Estado en {year} por {value}.")
        }
        (1, _) => format!("{who} firmó un contrato con el Estado en {year}. No dice su valor."),
        _ if priced == found => {
            format!("{who} firmó {found} contratos con el Estado en {year} por {value}.")
        }
        _ => format!(
            "{who} firmó {found} contratos con el Estado en {year}. Los {priced} que dicen su valor suman {value}."
        ),
    };
    said.say(text, &[first]);
    bought(said, rest, "le compró");
}

fn sector(said: &mut Said, step: &Step, rest: &[&Observation]) {
    let want = step.text("recipe_id").and_then(Want::of_recipe);
    for item in rest.iter().filter(|item| item.kind == Kind::Group).take(NAMED) {
        let (Some(value), Some(year), Some(place)) =
            (item.number("value"), count(item, "year"), &item.geography)
        else {
            continue;
        };
        let unit = item.fact("value").and_then(|fact| fact.unit.as_deref()).unwrap_or_default();
        let (label, place, size) = (&item.label, &place.name, amount(value, unit));
        let before = item.number("prior_value").zip(count(item, "prior_year"));
        let before = before
            .map(|(value, year)| format!(" En {year} fueron {}.", figure(value)))
            .unwrap_or_default();
        let text = match want {
            Some(Want::Crops) => {
                format!("En «{place}» se cosecharon {size} de «{label}» en {year}.")
            }
            Some(Want::Tourism) => format!("«{place}» tuvo {size} de «{label}» en {year}."),
            Some(Want::Sectors) => {
                format!(
                    "Las entidades de «{place}» del sector «{label}» firmaron {size} en {year}."
                )
            }
            Some(Want::Methods) => {
                format!("Las entidades de «{place}» firmaron {size} por «{label}» en {year}.")
            }
            _ => format!("Las entidades de «{place}» firmaron {size} de «{label}» en {year}."),
        };
        said.say(text + &before, &[item]);
    }
}

fn surveys(said: &mut Said, rest: &[&Observation]) {
    let of = |id: &str| rest.iter().copied().find(|item| item.value("indicator_id") == Some(id));
    let part = |item: &Observation| Some(format!("el {} %", figure(item.number("value")?)));
    for topic in &survey::TOPICS {
        let found: Option<Vec<&Observation>> = topic.figures.iter().map(|id| of(id)).collect();
        let Some(found) = found else { continue };
        let parts: Option<Vec<String>> = found.iter().map(|item| part(item)).collect();
        let year = found.first().and_then(|item| count(item, "year"));
        let (Some(parts), Some(year)) = (parts, year) else { continue };
        let [first, second, third] = parts.as_slice() else { continue };
        said.say((topic.said)(year, first, second, third), &found);
    }
}

fn comparison(said: &mut Said, items: &[&Observation]) {
    for item in items.iter().take(NAMED) {
        let values = item.number("left_value").zip(item.number("right_value"));
        let names = item.value("left_name").zip(item.value("right_name"));
        let (Some((left, right)), Some((from, to)), Some(year)) =
            (values, names, count(item, "year"))
        else {
            continue;
        };
        let unit = item.fact("left_value").and_then(|fact| fact.unit.as_deref()).unwrap_or("");
        let text = format!(
            "«{}» sumó {} en «{from}» y {} en «{to}» en {year}.",
            item.label,
            amount(left, unit),
            figure(right)
        );
        said.say(text, &[item]);
    }
}
