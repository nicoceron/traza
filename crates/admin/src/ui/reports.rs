//! Problems that people see in the evidence of a case, and what was decided about them.

use serde::Deserialize;
use traza_cases::{
    Cases,
    ui::{Sheet, back},
    work::Evidence,
};
use traza_kit::{Error, Identifier, Page as Slice, Str, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options,
    ui::{self, Choice, Item},
};

use super::{address, called, day, words, written};
use crate::feedback::{self, Category, Report, State, Submit, Triage};

const MANY: usize = 25;
const STEPS: usize = 50;

pub(super) fn routes() -> Routes {
    const ALL: &str = "/cases/{case}/problemas";
    const ONE: &str = "/cases/{case}/problemas/{id}";
    Routes::new().page(ALL, list).form(ALL, send).page(ONE, page).form(ONE, decide)
}

pub(super) fn href(case: &str, id: &str) -> String {
    traza_cases::ui::href(case, &format!("problemas/{id}"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    evidencia: Option<Identifier>,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct New {
    /// The version of the case that the person was looking at.
    revision: i64,
    evidencia: Identifier,
    problema: Category,
    explicacion: Str<3, 2000>,
    esperado: Str<3, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    revision: i64,
    estado: State,
    motivo: Str<3, 2000>,
}
unchecked!(Asked, New, Decision);

/// The frame of the case. These pages hang from its evidence.
fn frame(sheet: &Sheet, body: Html) -> Page {
    sheet.page(body).crumb(sheet.href("evidencia"), "Evidencia")
}

async fn list(caller: Caller, Path(case): Path<String>, Query(asked): Query<Asked>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, reports) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        Ok((sheet, feedback::list(tx, cases, &case, asked.cursor.as_deref(), MANY)?))
    })?;
    let chosen = asked.evidencia.as_deref().and_then(|id| sheet.work.evidence(id));
    let writes = caller.can("case:write");
    Ok(frame(
        &sheet,
        html! {
            @if let Some(item) = chosen { (new(&sheet, item, writes)) }
            (reported(&sheet, &reports, chosen.is_some()))
        },
    ))
}

fn new(sheet: &Sheet, item: &Evidence, writes: bool) -> Html {
    html! {
        section {
            h2 { "Reportar un problema con una evidencia" }
            div.row {
                a href=(sheet.href(&format!("evidencia#{}", item.evidence_id))) { (item.title()) }
                span { (item.kind.label()) }
                span.muted { "Leída el " (time::moment(item.observed_at)) }
            }
            @if writes {
                (sheet.form("problemas", html! {
                    (ui::hidden("evidencia", &item.evidence_id))
                    (ui::radios("problema", "Cuál es el problema", &options!(Category), ""))
                    (ui::textarea("explicacion", "Qué está mal").max(2000))
                    (ui::textarea("esperado", "Qué esperabas encontrar").max(2000))
                    p.muted { "El caso y la evidencia quedan como están. Quien revisa la calidad de los datos responde aquí mismo." }
                    (ui::submit("Enviar el reporte"))
                }))
            } @else { p { "Tu rol permite leer los reportes de este caso, pero no hacer uno nuevo." } }
        }
    }
}

fn reported(sheet: &Sheet, reports: &Slice<Report>, asking: bool) -> Html {
    html! {
        section {
            h2 { "Problemas reportados en este caso" }
            @if reports.items.is_empty() {
                p {
                    "Nadie ha reportado un problema."
                    @if !asking { " Para hacerlo, abre la " a href=(sheet.href("evidencia")) { "evidencia" } " y elige la que está mal." }
                }
            } @else {
                (ui::items(reports.items.iter().map(|report| {
                    let about = sheet.work.evidence(&report.submission.evidence_id);
                    let about = about.map_or_else(|| "Evidencia de una versión anterior".into(), Evidence::title);
                    Item::new(href(&report.submission.case_id, &report.feedback_id), report.submission.category.label())
                        .body(excerpt(&report.submission.explanation, 160))
                        .meta(words::report(report.status))
                        .meta(html! { (about) })
                        .meta(day(report.updated_at))
                })))
            }
            (ui::pager(reports.next_cursor.as_deref()))
        }
    }
}

struct View {
    report: Report,
    steps: Vec<(Report, String)>,
    evidence: Option<Evidence>,
    asker: String,
}

async fn page(caller: Caller, Path((case, id)): Path<(String, String)>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, view) = caller.read(|tx| {
        let report = feedback::get(tx, cases, &id, None)?;
        if report.submission.case_id != *case {
            return Err(Error::missing("FEEDBACK_NOT_FOUND", "Ese reporte no existe."));
        }
        let mut steps = Vec::new();
        for step in feedback::history(tx, cases, &id, None, STEPS)?.items {
            let author = called(tx, &step.updated_by)?;
            steps.push((step, author));
        }
        // The report keeps talking about the version of the case that its author saw.
        let seen = cases.get(tx, &case, Some(report.submission.case_revision))?;
        let evidence = seen.evidence(&report.submission.evidence_id).cloned();
        let asker = called(tx, &report.submitted_by)?;
        Ok((Sheet::open(tx, &case, cases)?, View { report, steps, evidence, asker }))
    })?;
    let reviews = caller.can("quality:review");
    let page = frame(
        &sheet,
        html! {
            div.split {
                div.stack {
                    section {
                        h2 { (view.report.submission.category.label()) }
                        h3 { "Qué está mal" }
                        (written(&view.report.submission.explanation))
                        h3 { "Qué se esperaba" }
                        (written(&view.report.submission.expected_behavior))
                    }
                    (decided(&view))
                    @if reviews { (decision(&view.report)) }
                }
                aside.stack { (about(&sheet, &view)) }
            }
        },
    );
    Ok(page.crumb(sheet.href("problemas"), "Problemas reportados"))
}

fn decided(view: &View) -> Html {
    // The first step only says that the report arrived.
    let entries: Vec<_> = view
        .steps
        .iter()
        .filter(|(step, _)| step.revision > 1)
        .map(|(step, author)| {
            let what = html! { strong { (author) } (written(&step.rationale)) };
            (step.updated_at, what, Some(words::report(step.status)))
        })
        .collect();
    html! {
        section {
            h2 { "Qué se decidió" }
            @if entries.is_empty() { p { "Todavía nadie lo ha revisado." } } @else { (ui::history(&entries)) }
        }
    }
}

fn decision(report: &Report) -> Html {
    let states = [State::Reviewing, State::Resolved, State::Declined, State::Open];
    let states: Vec<Choice> = states
        .into_iter()
        .filter(|state| *state != report.status)
        .map(|state| Choice::new(state.as_str(), state.label()))
        .collect();
    html! {
        section {
            h2 { "Decidir" }
            p.muted { "Decidir no cambia la evidencia. Si hay que corregir algo, hazlo en el caso o en su fuente." }
            (ui::form(&href(&report.submission.case_id, &report.feedback_id), html! {
                (ui::hidden("revision", report.revision))
                (ui::radios("estado", "Cómo queda el reporte", &states, ""))
                (ui::textarea("motivo", "Por qué").max(2000))
                (ui::submit("Guardar la decisión"))
            }))
        }
    }
}

fn about(sheet: &Sheet, view: &View) -> Html {
    let about = &view.report.submission;
    let mut rows = vec![("Estado", words::report(view.report.status))];
    if let Some(item) = &view.evidence {
        let still = sheet.work.evidence(&item.evidence_id).is_some();
        rows.push(("Evidencia", html! {
            @if still { a href=(sheet.href(&format!("evidencia#{}", item.evidence_id))) { (item.title()) } }
            @else { (item.title()) br; span.muted { "Ya no está en el caso" } }
        }));
        rows.push(("Leída el", html! { (time::moment(item.observed_at)) }));
    }
    rows.push(("Versión del caso", html! { (about.case_revision) }));
    rows.push(("Quién lo reportó", html! { (view.asker) }));
    if let Some((first, _)) = view.steps.iter().find(|(step, _)| step.revision == 1) {
        rows.push(("Cuándo", day(first.updated_at)));
    }
    let help = address(
        "/support/nueva",
        &[("caso", Some(&about.case_id)), ("reporte", Some(&view.report.feedback_id))],
    );
    html! {
        section { h2 { "Sobre este reporte" } (ui::facts_lines(rows)) }
        p { a href=(help) { "Pedir ayuda con esto" } }
    }
}

async fn send(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<New>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let report = caller.write(|tx| {
        let seen = cases.get(tx, &case, Some(form.revision))?;
        let item = seen.evidence(&form.evidencia).ok_or_else(|| {
            Error::conflict(
                "FEEDBACK_EVIDENCE_MISMATCH",
                "Esa evidencia ya no está en el caso. Ábrelo de nuevo.",
            )
        })?;
        let body = Submit {
            case_id: seen.case_id.clone(),
            case_revision: seen.revision,
            case_sha256: seen.sha256.clone(),
            evidence_id: item.evidence_id.clone(),
            evidence_sha256: item.sha256.clone(),
            category: form.problema,
            explanation: form.explicacion,
            expected_behavior: form.esperado,
        };
        feedback::submit(tx, cases, &body, &key)
    })?;
    Ok(back(&case, &format!("problemas/{}", report.feedback_id), "Enviamos el reporte"))
}

async fn decide(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Decision>,
) -> Out<Response> {
    let body =
        Triage { expected_revision: form.revision, status: form.estado, rationale: form.motivo };
    caller.write(|tx| feedback::triage(tx, caller.get::<Cases>(), &id, &body, &key))?;
    Ok(back(&case, &format!("problemas/{id}"), "Guardamos la decisión"))
}
