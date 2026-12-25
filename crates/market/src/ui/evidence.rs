//! Evidence of a case that came from this slice: a company of a directory or the answer of a
//! list. Cases saved by the previous application are drawn with what they have.

use chrono::NaiveDate;
use serde_json::Value;
use traza_cases::work::{Evidence, EvidenceKind};
use traza_kit::{At, fmt, nit, time};
use traza_web::{
    Html, html, on_paper,
    ui::{self, Tone},
};

use super::{
    lists::{gaps, record, result},
    parts::outside,
};
use crate::{
    ciiu,
    companies::Directory,
    lists::{List, Record, State, list, unread},
    names::sentence,
};

/// How a piece of evidence reads, or nothing when it belongs to somebody else.
pub fn show(item: &Evidence) -> Option<Html> {
    match item.kind {
        EvidenceKind::Directory if item.payload.contains_key("candidate_id") => Some(company(item)),
        EvidenceKind::Screening => {
            let check = item.payload.get("check")?;
            list(check["source_id"].as_str()?).map(|list| answer(list, check))
        }
        _ => None,
    }
}

fn company(item: &Evidence) -> Html {
    let text = |name: &str| item.text(name).filter(|text| !text.is_empty()).map(str::to_owned);
    let day = |name: &str| {
        item.text(name).and_then(|text| text.parse::<NaiveDate>().ok()).map(time::date)
    };
    let source = item.payload.get("source_ids").and_then(|ids| ids[0].as_str());
    let source = source.and_then(Directory::parse);
    let ending = || text("identifier_masked").map(|masked| masked.replace('*', ""));
    let number = text("tax_id")
        .map(|nit| nit::display(&nit))
        .or_else(|| ending().map(|end| format!("Terminado en {end}")));
    let activity = text("activity").map(|code| match ciiu::name(&code) {
        Some(name) => format!("{name} ({code})"),
        None => code,
    });
    let rows = [
        ("NIT", number),
        ("Estado", text("registration_status").map(|status| sentence(&status))),
        ("Ciudad", text("city")),
        ("Departamento", text("department")),
        ("Cámara de comercio", text("chamber")),
        ("Actividad", activity),
        ("Tipo de organización", text("legal_form").map(|form| sentence(&form))),
        ("Registrada desde", day("registered_on")),
        ("Última renovación", text("last_renewed_year")),
    ];
    let rows = rows.into_iter().filter_map(|(name, value)| Some((name, html! { (value?) })));
    let is = |name: &str| item.payload.get(name) == Some(&Value::Bool(true));
    html! {
        @if is("sample") {
            p { "Es una empresa de ejemplo, inventada." }
        } @else if let Some(directory) = source {
            p { "Así aparece en " (outside(&directory.page(), directory.label())) "." }
        }
        (ui::facts(rows))
        @if is("literal_name_conflict") {
            (ui::note(Tone::Warn, "La misma fuente usa más de un nombre para este NIT", "Confirma cuál es el nombre vigente antes de decidir."))
        }
        @if !on_paper() {
            p { a href={ "/suppliers/" (item.source_identity) } { "Ver todo lo que se sabe de esta empresa" } }
        }
    }
}

/// How the status that a case keeps reads as an answer.
fn state(status: &str) -> State {
    match status {
        "matched" => State::Found,
        "no_name_candidate" => State::Clear,
        "partial" => State::Partial,
        _ => State::Unread,
    }
}

fn answer(list: &List, check: &Value) -> Html {
    let state = state(check["status"].as_str().unwrap_or_default());
    let records = |name: &str| -> Vec<Record> {
        serde_json::from_value(check[name].clone()).unwrap_or_default()
    };
    let codes: Vec<String> = serde_json::from_value(check["errors"].clone()).unwrap_or_default();
    let (found, similar) = (records("candidates"), records("similar"));
    let published = check["source_updated_at"].as_str().and_then(At::parse).map(time::moment);
    let count = check["records"].as_u64().or(check["primary_organizations_checked"].as_u64());
    let rows = [
        ("Fecha de la lista", published),
        ("Registros comparados", count.filter(|count| *count > 0).map(fmt::int)),
        ("Cómo se comparó", check["compared"].as_str().map(str::to_owned)),
    ];
    let rows = rows.into_iter().filter_map(|(name, value)| Some((name, html! { (value?) })));
    html! {
        p { (result(state)) }
        @if check["sample"] == true { p { "Es una lista de ejemplo, con nombres inventados." } }
        @if state == State::Unread {
            p { (unread(list.id, codes.first().map_or("", String::as_str), "")) " No sabemos si está en ella." }
        } @else {
            (ui::facts(rows))
            @if !codes.is_empty() { p.muted { (gaps(&codes)) } }
        }
        @for item in &found { (record(list, item)) }
        @if !similar.is_empty() {
            (ui::more("Nombres parecidos que no son una coincidencia", html! {
                div.stack { @for item in &similar { (record(list, item)) } }
            }))
        }
        p { (outside(list.page, "Consultar en la página oficial")) }
    }
}
