//! Asking for help, with what Traza already knows about the failure or the case.

use serde::Deserialize;
use traza_cases::{Cases, folder::VISIBLE};
use traza_db::Tx;
use traza_kit::{Check, Error, Identifier, Result, Str, text::excerpt, time, unchecked};
use traza_source::usage::Outcome;
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, options, redirect_with,
    ui::{self, Choice, Section},
};

use super::{help::href, reports, words};
use crate::{
    acting::Acting,
    failure::{self, Failed},
    feedback::{self, Report},
    support::{self, Category, Submit},
};

/// Cases that the form offers. Whoever comes from another one finds it chosen too.
const CASES: i64 = 50;

pub(super) fn routes() -> Routes {
    Routes::new().page("/support/nueva", page).form("/support/nueva", send)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct About {
    traza: Option<Identifier>,
    caso: Option<Identifier>,
    /// A report about some evidence of that case.
    reporte: Option<Identifier>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct New {
    resumen: Str<3, 200>,
    detalle: Str<10, 4000>,
    tema: Category,
    caso: Option<Identifier>,
    traza: Option<Identifier>,
    reporte: Option<Identifier>,
}
unchecked!(About, New);

/// What Traza already knows, so that nobody has to write it.
#[derive(Default)]
struct Known {
    failed: Option<Failed>,
    /// The failure came from a limit that this person may see.
    limited: bool,
    /// A report with the title of its case.
    report: Option<(Report, String)>,
    /// The case chosen in the form, and the ones it offers.
    case: Option<String>,
    cases: Vec<Choice>,
}

async fn page(caller: Caller, Query(about): Query<About>) -> Out<Page> {
    let known = caller.read(|tx| known(tx, caller.get(), &about))?;
    let category = known.failed.as_ref().map(|failed| match failed.outcome {
        Some(Outcome::Refused) => Category::Usage,
        _ => Category::Failure,
    });
    let category = category.or(known.report.as_ref().map(|_| Category::Data));
    let summary = known.failed.as_ref().map(words::failed);
    let summary = summary.or(known.report.as_ref().map(|(report, _)| {
        format!("Problema con una evidencia. {}", report.submission.category.label())
    }));
    Ok(Page::new("Pedir ayuda", Section::None).crumb("/support", "Ayuda").body(html! {
        div.split {
            div.stack {
                (already(&known))
                (ui::form("/support/nueva", html! {
                    @if let Some(trace) = &about.traza { (ui::hidden("traza", trace)) }
                    (ui::text("resumen", "Qué pasa, en una frase").max(200).maybe(summary)
                        .placeholder("No puedo abrir el informe de un caso"))
                    (ui::textarea("detalle", "Cuéntalo con más detalle").max(4000)
                        .hint("Qué intentabas hacer, qué esperabas y qué pasó."))
                    (ui::select("tema", "Sobre qué es", options!(Category)).maybe(category))
                    @if let Some((report, _)) = &known.report {
                        (ui::hidden("caso", &report.submission.case_id))
                        (ui::hidden("reporte", &report.feedback_id))
                    } @else if !known.cases.is_empty() {
                        (ui::select("caso", "Con qué caso tiene que ver", known.cases).optional()
                            .placeholder("Con ninguno").maybe(known.case))
                    }
                    (ui::submit("Enviar la solicitud"))
                }))
            }
            aside.stack { (readers(&caller)) }
        }
    }))
}

fn known(tx: &Tx, cases: &Cases, about: &About) -> Result<Known> {
    let by = Acting::own(tx)?;
    let failed = about.traza.as_deref().map(|trace| failure::find(&by, trace)).transpose()?;
    let failed = failed.flatten();
    let refused = failed.as_ref().is_some_and(|failed| failed.outcome == Some(Outcome::Refused));
    let limited = refused && tx.can("usage:read");
    if !tx.can("case:read") {
        return Ok(Known { failed, limited, ..Known::default() });
    }
    if let Some(id) = &about.reporte {
        let report = feedback::get(tx, cases, id, None)?;
        let title = cases.get(tx, &report.submission.case_id, None)?.title.to_string();
        return Ok(Known { failed, limited, report: Some((report, title)), ..Known::default() });
    }
    let wanted = about.caso.as_ref().map(Identifier::as_str);
    let wanted = wanted.or(failed.as_ref().and_then(|failed| failed.case_id.as_deref()));
    let cases: Vec<(String, String)> = tx.all(
        &format!(
            "SELECT c.case_id, c.title FROM cases_case c WHERE c.tenant_id = ?1 AND {VISIBLE}
             ORDER BY c.case_id = ?2 DESC, c.updated_at DESC, c.case_id DESC LIMIT ?3"
        ),
        (tx.tenant()?, wanted.unwrap_or_default(), CASES),
        |row| Ok((row.get(0)?, row.get(1)?)),
    )?;
    let case = wanted.filter(|wanted| cases.iter().any(|(id, _)| id == wanted)).map(Into::into);
    Ok(Known { failed, limited, case, cases: ui::choices(cases), ..Known::default() })
}

fn already(known: &Known) -> Html {
    let mut rows = Vec::new();
    if let Some(failed) = &known.failed {
        rows.extend([
            ("Qué pasó", html! { (words::failed(failed)) }),
            (
                "Por qué",
                html! {
                    (words::reason(failed))
                    @if known.limited { br; a href="/usage" { "Ver los límites de consumo" } }
                },
            ),
            ("Cuándo", html! { (time::moment(failed.occurred_at)) }),
        ]);
    }
    if let Some((report, title)) = &known.report {
        let about = &report.submission;
        rows.extend([
            ("Problema reportado", html! {
                a href=(reports::href(&about.case_id, &report.feedback_id)) { (about.category.label()) }
                br; span.muted { (excerpt(&about.explanation, 160)) }
            }),
            ("Caso", html! { (title) }),
        ]);
    }
    html! {
        @if !rows.is_empty() {
            section {
                h2 { "Lo que Traza ya sabe" }
                (ui::facts_lines(rows))
                p.muted { "Va con tu solicitud. No tienes que escribirlo." }
            }
        }
    }
}

/// Who will read it and what they can see, so people know what to write.
fn readers(caller: &Caller) -> Html {
    html! {
        section {
            h2 { "Quién la lee" }
            @if caller.can("support:triage") { p { "Como administras esta instalación, la lees y la respondes tú." } }
            @else if caller.cfg.local() { p { "La lee quien administra esta instalación de Traza." } }
            @else {
                p { "La lee el equipo de Traza. No puede abrir tus casos, así que cuenta lo necesario para entenderla." }
            }
            p { "La respuesta aparece en Ayuda. Cuando llegue, lo verás al pie de cada página." }
        }
        section {
            h2 { "Qué no escribir" }
            p { "Contraseñas, claves de acceso y datos personales que no hagan falta." }
        }
    }
}

async fn send(caller: Caller, Form(key, form): Form<New>) -> Out<Response> {
    // A request always names a failure or a case. One that has neither names itself, always in
    // the same way, so sending the form twice is still one request.
    let itself = || Identifier::new(key.part("support").as_str()).map_err(Error::internal);
    let trace = match (form.traza, &form.caso) {
        (None, None) => Some(itself()?),
        (trace, _) => trace,
    };
    let body = Submit {
        category: form.tema,
        summary: form.resumen,
        description: form.detalle,
        trace_id: trace,
        case_id: form.caso,
        feedback_id: form.reporte,
    };
    body.check()?;
    let request =
        caller.write(|tx| support::submit(&Acting::own(tx)?, caller.get(), &body, &key))?;
    Ok(redirect_with(href(&request.request_id), "Enviamos tu solicitud"))
}
