//! How a comparison with a private list looks inside a case.

use serde_json::Value;
use traza_cases::{
    policy,
    ui::Sheet,
    work::{Evidence, EvidenceKind},
};
use traza_db::Tx;
use traza_kit::{Result, fmt, time};
use traza_web::{
    Html, ToHtml, html,
    ui::{self, Line},
};

use super::versions::holds;
use crate::lists::{
    in_cases::{self, UseState},
    matching::{Candidate, Match, MatchStatus},
    store,
};

/// The comparison itself: what was compared and who it may be.
pub fn show(item: &Evidence) -> Option<Html> {
    if item.kind != EvidenceKind::PrivateList {
        return None;
    }
    let found: Match = serde_json::from_value(Value::Object(item.payload.clone())).ok()?;
    let (list, status) = (&found.list, found.status);
    let line = match status {
        MatchStatus::Exact | MatchStatus::Names => Line::Review,
        MatchStatus::None if found.list.review_overdue => Line::Missing,
        MatchStatus::None => Line::Rule,
        MatchStatus::Unavailable => Line::Missing,
    };
    Some(html! {
        p { (ui::line_with(line, status.label())) }
        (ui::facts([
            ("Lista propia", html! { (list.name) }),
            ("Uso", html! { (list.purpose_code.label()) }),
            ("Versión", html! { (list.version) }),
            ("Entradas comparadas", html! { (fmt::int(list.active_entries - list.expired_entries_excluded)) }),
        ]))
        @if let Some(reason) = &found.reason { p { (unusable(reason)) } }
        @if list.review_overdue {
            p { "Nadie ha revisado la lista desde el " (time::date(list.review_due_on)) ", así que no encontrar a la empresa no cuenta como respuesta." }
        }
        @if !found.candidates.is_empty() { (candidates(&found.candidates)) }
        @if found.truncated { p.muted { "Hay más coincidencias de las que se muestran." } }
        @if status == MatchStatus::None && found.reason.is_none() {
            p.muted { "Solo dice que esta versión de la lista no la trae con el mismo nombre" @if found.subject.identifier_masked.is_some() { " o NIT" } ". Los nombres parecidos no se buscan." }
        }
        @if found.not_checked.iter().any(|what| what == "company_identifier") {
            p.muted { "La comparación se hizo solo por nombre, porque la fuente no dio el NIT completo." }
        }
    })
}

fn candidates(found: &[Candidate]) -> Html {
    ui::table(["Entrada", "Cómo coincide", "NIT", "Categoría"])
        .caption("Entradas que pueden ser la misma empresa")
        .rows(found.iter().map(|entry| {
            vec![
                ui::cell(html! {
                    (entry.primary_name)
                    @if entry.matched_value != entry.primary_name && entry.identifier_masked.as_ref() != Some(&entry.matched_value) {
                        small { "También " (entry.matched_value) }
                    }
                }),
                ui::cell(html! {
                    (entry.method.label())
                    @if entry.identifier_conflict { small { "Pero con otro NIT" } }
                }),
                ui::cell(html! {
                    @match &entry.identifier_masked { Some(nit) => span.num { (nit) }, None => span.muted { "Sin NIT" } }
                }),
                ui::cell(html! { (entry.category) }),
            ]
        }))
        .to_html()
}

/// Why the list could not be used, in plain words.
fn unusable(reason: &str) -> &'static str {
    match reason {
        "PRIVATE_LIST_RETIRED" => "La lista estaba retirada.",
        "PRIVATE_LIST_EXPIRED" => "Ya había terminado el plazo para conservar la lista.",
        "PRIVATE_LIST_OWNER_UNAVAILABLE" => "Quien responde por la lista ya no tenía acceso.",
        _ => "La lista todavía no tenía entradas.",
    }
}

/// The lists the policy of a case asks for, whether each comparison still holds, and the
/// button to compare again.
pub fn panel(tx: &Tx, sheet: &Sheet) -> Result<Option<Html>> {
    let work = &sheet.work;
    let rules = in_cases::rules(work)?;
    if rules.is_empty() {
        return Ok(None);
    }
    let policy = policy::pinned(&work.evidence)?.map(|policy| policy.policy_id);
    let policy = format!("/policies/{}", policy.as_deref().unwrap_or_default());
    let uses = in_cases::uses(tx, &work.content, &work.evidence)?;
    let opens = tx.can("private_list:read");
    let mut rows = Vec::with_capacity(rules.len());
    for rule in &rules {
        let name = store::card(tx, &rule.source_id, None)?.metadata.name.to_string();
        let done = uses.iter().find(|done| done.check_id == rule.check_id);
        rows.push(vec![
            ui::cell(html! {
                @if opens { a href=(super::href(&rule.source_id, "")) { (name) } } @else { (name) }
            }),
            ui::cell(match done {
                Some(done) => holds(done.state),
                None => ui::mark(ui::Mark::Open, "Sin comparar"),
            }),
        ]);
    }
    let compares = tx.can("case:write") && tx.can("private_list:screen");
    let over = uses.iter().any(|done| matches!(done.state, UseState::Retired | UseState::Expired));
    let stale = uses.len() < rules.len() || uses.iter().any(|done| done.state != UseState::Current);
    let class = if stale && !over { "btn main" } else { "btn" };
    Ok(Some(html! {
        section {
            h3 { "Tus listas" }
            (ui::table(["Lista propia", "Comparación"]).label("Tus listas").rows(rows))
            @if over {
                p { "Una de las listas ya no se usa. Pide otra en la " a href=(policy) { "política" } " y aplica al caso la versión nueva." }
            }
            @if compares {
                (sheet.form("listas-propias", html! {
                    div.row { button class=(class) type="submit" { "Comparar con tus listas" } }
                }))
            }
        }
    }))
}
