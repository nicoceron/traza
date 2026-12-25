//! The reports of a case: the one that would come out now, and the ones already issued.

use serde::Deserialize;
use traza_cases::{
    Cases,
    ui::{Sheet, back},
    work::Disposition,
};
use traza_kit::{time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, on_paper,
    ui::{self, Item, Mark, Tone},
};

use super::{genre, paper, place, retention};
use crate::{
    issued::{self, COVERED, Listed, Status},
    paper::html as setter,
    retention::{self as gone, Amount},
    shares::{self, Share},
};

/// Issued reports shown before folding the rest.
const FIRST: usize = 3;

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases/{case}/informes", tab).form("/cases/{case}/informes", issue)
}

async fn tab(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, reports, removed, shared, issuer) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let reports = issued::list(tx, cases, &case)?;
        let removed = gone::removed(tx, &case)?;
        let shared = if tx.can("report:share") { shares::open_in(tx, &case)? } else { Vec::new() };
        Ok((sheet, reports, removed, shared, issued::issuer(tx, tx.principal_id()?)?))
    })?;
    let issued = current(&sheet, &reports);
    let listed = all(&caller, &sheet, &reports, removed);
    if on_paper() {
        return Ok(sheet.page(listed));
    }
    let links = outside(&case, &shared);
    let page = if let Some(report) = issued {
        sheet.page(html! {
            div.split[!shared.is_empty()] {
                div.stack { (known(&sheet, report)) (listed) }
                @if !shared.is_empty() { aside.stack { (links) } }
            }
        })
    } else {
        let input = issued::preview(cases, &sheet.work)?;
        let paper = paper(&caller, &input, &sheet.names, &issuer, None)?;
        sheet.page(html! {
            div.split {
                div.stack { (next(&caller, &sheet)) }
                aside.stack { (listed) (links) }
            }
            section {
                h2 { "Así saldría hoy" }
                p.muted { "Es una vista previa de la versión " (sheet.work.revision) " del caso. Todavía no es un informe." }
            }
            (setter::article(&paper, false))
        })
    };
    Ok(page.style(setter::STYLE))
}

/// The report of what the case says today.
fn current<'a>(sheet: &Sheet, reports: &'a [Listed]) -> Option<&'a Listed> {
    reports.iter().find(|report| {
        report.revision == sheet.work.revision
            && report.state.template_code != COVERED
            && report.state.status != Status::Failed
    })
}

fn known(sheet: &Sheet, report: &Listed) -> Html {
    let ready = report.state.status.done();
    html! {
        section {
            h2 { @if ready { "El informe está al día" } @else { "El informe se está preparando" } }
            p {
                "Es de la versión " (report.revision) ", la última del caso. "
                "No cambia aunque el caso cambie. Cuando eso pase se puede emitir otro."
            }
            (ui::main_btn(&place(&sheet.work.case_id, &report.state.report_id, ""), "Abrir el informe"))
        }
    }
}

/// The one thing to do next, while this version has no report: decide or issue.
fn next(caller: &Caller, sheet: &Sheet) -> Html {
    let work = &sheet.work;
    if work.content.decision.disposition == Disposition::Pending {
        return html! {
            section {
                h2 { "Falta la decisión" }
                p { "El informe cuenta qué se decidió y por qué, y este caso no tiene una decisión registrada. Regístrala y vuelve para emitirlo." }
                (ui::main_btn(&sheet.href("decision"), "Registrar la decisión"))
            }
        };
    }
    html! {
        section {
            h2 { "Emitir el informe" }
            p { "Se guarda tal como lo ves abajo, con la versión " (work.revision) " del caso. Un informe emitido no cambia. Si el caso cambia después, emites otro y este se conserva." }
            @if caller.can("report:create") {
                (sheet.form("informes", ui::submit("Emitir informe")))
            } @else {
                (ui::note(Tone::Info, "Tu rol no puede emitir informes", "Pídelo a alguien del equipo que haga análisis o administre el espacio."))
            }
        }
    }
}

fn all(caller: &Caller, sheet: &Sheet, reports: &[Listed], removed: Amount) -> Html {
    let row = |report: &Listed| {
        let state = &report.state;
        let title = format!("{}, versión {}", genre(state), report.revision);
        let by = sheet.names.of(&state.requested_by);
        let day = time::date(state.created_at.local_date());
        let item = Item::new(place(&sheet.work.case_id, &state.report_id, ""), title)
            .body(format!("{day}, {by}"));
        match state.status {
            Status::Ready | Status::Released if report.revision == sheet.work.revision => {
                item.meta(ui::mark(Mark::Full, "De la versión actual"))
            }
            Status::Ready | Status::Released => item.meta("El caso cambió después"),
            Status::Failed => item.meta(ui::mark(Mark::Stop, "No salió")),
            other => item.meta(ui::mark(Mark::Half, other.label())),
        }
    };
    let older =
        |report: &Listed| report.state.status.done() && report.revision < sheet.work.revision;
    let older = reports.iter().any(older);
    html! {
        section {
            h2 { "Informes emitidos" }
            @if removed.total() > 0 {
                p.muted {
                    (retention::amount(removed)) @if removed.total() == 1 { " se borró" } @else { " se borraron" }
                    " al terminar el plazo del caso."
                    @if caller.can("case:lifecycle") {
                        " " a href=(retention::href(&sheet.work.case_id, "comprobante")) { "Ver el comprobante" }
                    }
                }
            } @else if reports.is_empty() {
                p.muted {
                    @if on_paper() { "Ninguno." }
                    @else { "Ninguno todavía. Cuando emitas el primero, queda aquí con su PDF." }
                }
            }
            @if !reports.is_empty() {
                @if older && !on_paper() {
                    p { a href=(sheet.href("informes/comparar")) { "Comparar informes" } }
                }
                (ui::items(reports.iter().take(FIRST).map(row)))
                @if reports.len() > FIRST {
                    (ui::more(&format!("Ver los otros {}", reports.len() - FIRST), ui::items(reports.iter().skip(FIRST).map(row))))
                }
            }
        }
    }
}

/// Who can read something of this case without being on the team.
fn outside(case: &str, shared: &[Share]) -> Html {
    let row = |share: &Share| {
        Item::new(place(case, &share.report_id, "compartir"), &share.audience)
            .body(format!("Abre hasta el {}", time::moment(share.expires_at)))
            .meta(format!("Informe de la versión {}", share.case_revision))
    };
    html! {
        @if !shared.is_empty() {
            section { h2 { "Enlaces que abren hoy" } (ui::items(shared.iter().map(row))) }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Issue {
    revision: i64,
}
unchecked!(Issue);

async fn issue(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Issue>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let asked = caller.write(|tx| issued::ask(tx, cases, &case, form.revision, &key))?;
    let state = issued::run(&caller.app, &caller.actor, &asked.report_id).await?;
    Ok(back(&case, &format!("informes/{}", state.report_id), outcome(state.status)))
}

/// What to say after asking for a report.
pub(super) fn outcome(status: Status) -> &'static str {
    match status {
        Status::Failed => "No se pudo preparar",
        _ if status.done() => "Informe emitido",
        _ => "Se está preparando",
    }
}
