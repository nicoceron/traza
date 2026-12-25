//! One report: the document exactly as its file, and what can be done with it.

use http::{HeaderMap, StatusCode};
use traza_cases::{Cases, ui::Sheet, work::Revision};
use traza_kit::{
    At, Error, Result, error, fmt,
    text::{small, together},
    time,
};
use traza_web::{
    Caller, Html, Out, Page, Path, Response, Routes, html, on_paper,
    ui::{self, Item, Tone},
};

use super::{compare, file_name, page, paper, place, retention};
use crate::{
    covered::{self, Receipt},
    issued::{self, COVERED, CaseReport, FileKind, Source, State, Status, api::download},
    paper::html as setter,
    shares::{self, Share},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/informes/{report}", read)
        .page("/cases/{case}/informes/{report}/archivo/{kind}", file)
}

type Report = (String, String);

/// A report with its case today and the version of the case it speaks about.
pub(super) struct Known {
    pub sheet: Sheet,
    pub report: CaseReport,
    asked_at: At,
    pub issuer: String,
    pub then: Revision,
}

pub(super) fn known(caller: &Caller, case: &str, report: &str) -> Result<Known> {
    let cases = caller.get::<Cases>();
    caller.read(|tx| {
        let sheet = Sheet::open(tx, case, cases)?;
        let report = issued::get(tx, cases, case, report)?;
        let bound = issued::bound(tx, &report.state.report_id)?;
        Ok(Known {
            issuer: issued::issuer(tx, &report.state.requested_by)?,
            then: cases.get(tx, case, Some(report.revision))?,
            asked_at: bound.map_or(report.state.created_at, |bound| bound.requested_at),
            sheet,
            report,
        })
    })
}

async fn read(caller: Caller, Path((case, report)): Path<Report>) -> Out<Page> {
    let known = match known(&caller, &case, &report) {
        Err(error) if error.code() == "REPORT_CONTENT_REMOVED" => {
            return Ok(gone(&caller, &case, &report)?);
        }
        known => known?,
    };
    let state = &known.report.state;
    if !state.status.done() {
        return Ok(waiting(&caller, &known));
    }
    let copy = issued::open(&caller, &report, FileKind::Html)?;
    let stored = setter::stored(&copy.bytes);
    let source = caller.read(|tx| issued::source(tx, &caller, &case, &report, None))?;
    let old = stored.is_none();
    let article = match stored {
        Some(article) => article,
        None => {
            let by = known.sheet.names.of(&state.requested_by);
            let issued = Some((known.asked_at, by));
            let paper = paper(&caller, &source.input, &known.sheet.names, &known.issuer, issued)?;
            setter::article(&paper, true)
        }
    };
    let title =
        if state.template_code == COVERED { "Copia con partes cubiertas" } else { "Informe" };
    let title = format!("{title}, {}", known.then.title);
    let page = page(&title, &case, &known.sheet.work.title).no_heading();
    Ok(page.body(html! {
        (path(&known))
        div.row.actions { (actions(&caller, &case, state)) }
        (flags(&caller, &known, &source)?)
        (copies(&caller, &known)?)
        @if old {
            (ui::note(Tone::Info, "", "Este informe se emitió con la versión anterior de Traza. Aquí lo ves con el diseño de hoy. Los archivos que descargas son los originales."))
        }
        (article)
    }))
}

/// What Traza still knows of a report whose files were removed, for whoever kept its address.
fn gone(caller: &Caller, case: &str, report: &str) -> Result<Page> {
    let (sheet, bound) = caller.read(|tx| {
        Ok((Sheet::open(tx, case, caller.get::<Cases>())?, issued::bound(tx, report)?))
    })?;
    let was = bound.map(|bound| {
        let day = time::date(bound.requested_at.local_date());
        format!("Era de la versión {} del caso y se emitió el {day}. ", bound.revision)
    });
    let lead = "Sus archivos se borraron al terminar el plazo del caso.";
    Ok(page("Este informe ya se borró", case, &sheet.work.title)
        .status(StatusCode::NOT_FOUND)
        .lead(format!("{}{lead}", was.unwrap_or_default()))
        .body(html! { div.row {
            (ui::main_btn(&sheet.href("informes"), "Ver los informes del caso"))
            @if caller.can("case:lifecycle") {
                (ui::btn(&retention::href(case, "comprobante"), "Ver el comprobante"))
            }
        } }))
}

/// The way back, above a document that brings its own heading.
fn path(known: &Known) -> Html {
    let sheet = &known.sheet;
    let (case, reports) = (sheet.href(""), sheet.href("informes"));
    ui::crumbs([
        ("/cases", "Casos"),
        (case.as_str(), sheet.work.title.as_str()),
        (reports.as_str(), "Informes"),
    ])
}

/// The files of a report besides the one to print.
const OTHERS: [(FileKind, &str); 3] = [
    (FileKind::Html, "Página web"),
    (FileKind::Input, "Datos en JSON"),
    (FileKind::Evidence, "Soportes en JSON"),
];

fn actions(caller: &Caller, case: &str, state: &State) -> Html {
    let to = |part: &str| place(case, &state.report_id, part);
    let original = state.template_code != COVERED;
    if on_paper() {
        // The files are in the folder of this page, and nothing here opens a menu.
        let has = |kind: FileKind| state.file(kind).is_some();
        let file = |kind: FileKind| to(&format!("archivo/{}", address(kind)));
        return html! {
            @if has(FileKind::Pdf) { a.btn.main href=(file(FileKind::Pdf)) { "Abrir el PDF" } }
            @for (kind, name) in OTHERS.into_iter().filter(|(kind, _)| has(*kind)) {
                a href=(file(kind)) { (name) }
            }
        };
    }
    html! {
        // Whoever is no longer signed in gets a page, which `download` would save as a file.
        a.btn.main href=(to("archivo/pdf")) target="_self" { "Descargar PDF" }
        button.btn type="button" data-print { "Imprimir" }
        @if original && caller.can("report:create") { (ui::btn(&to("cubrir"), "Cubrir partes")) }
        @if caller.can("report:share") { (ui::btn(&to("compartir"), "Compartir")) }
        (ui::menu("Otros archivos", html! {
            @for (kind, name) in OTHERS {
                a href=(to(&format!("archivo/{}", address(kind)))) target="_self" { (name) }
            }
        }))
    }
}

/// What the team should know about this report that the report itself cannot say.
fn flags(caller: &Caller, known: &Known, source: &Source) -> Result<Html> {
    let (state, work) = (&known.report.state, &known.sheet.work);
    let case = &work.case_id;
    let lapsed = known.then.content.decision.lapsed(time::today());
    let copy = (state.template_code == COVERED)
        .then(|| caller.read(|tx| covered::receipt(tx, &state.report_id)))
        .transpose()?;
    let shared: Vec<Share> = if caller.can("report:share") {
        let open = caller.read(|tx| shares::open_in(tx, case))?;
        open.into_iter().filter(|share| *share.report_id == *state.report_id).collect()
    } else {
        Vec::new()
    };
    let behind = work.revision > known.report.revision;
    let changed = if behind && copy.is_none() {
        compare::since(caller, &source.input, work, &known.sheet.names)?
    } else {
        Vec::new()
    };
    Ok(html! {
        @if let Some(receipt) = &copy {
            (ui::notice(Tone::Info, "Copia para alguien de afuera", html! {
                p { "Salen " (receipt.field_ids.len()) " partes. La hizo " (known.sheet.names.of(&receipt.created_by)) " el " (time::date(receipt.created_at.local_date())) "." }
                p { a href=(place(case, &receipt.parent.report_id, "")) { "Abrir el informe original" } }
            }))
        }
        @if behind {
            (ui::notice(Tone::Warn, "El caso cambió después de este informe", html! {
                p { "Este habla de la versión " (known.report.revision) " y no cambia. El caso va en la versión " (work.revision) "." }
                @if !changed.is_empty() { p { "Hay cambios en " (listed(&changed)) "." } }
                p.row {
                    @if copy.is_none() && !on_paper() { a href=(known.sheet.href(&format!("informes/comparar?antes={}", state.report_id))) { "Ver qué cambió" } }
                    a href=(known.sheet.href("informes")) { "Ver el informe de hoy" }
                }
            }))
        }
        @if lapsed {
            (ui::notice(Tone::Warn, "La aprobación de este informe ya venció", "Quien lo lea debe saberlo. Para volver a aprobar, registra una decisión nueva y emite otro informe."))
        }
        @if let Some(last) = shared.last() {
            (ui::notice(Tone::Info, "Alguien de afuera lo puede abrir", html! {
                p { "Hay " (fmt::count(shared.len() as i64, "enlace abierto", "enlaces abiertos")) ", y el último vence el " (time::moment(last.expires_at)) ". " a href=(place(case, &state.report_id, "compartir")) { "Ver los enlaces" } }
            }))
        }
    })
}

/// The covered copies that already exist, so nobody makes the same one twice.
fn copies(caller: &Caller, known: &Known) -> Result<Html> {
    let made = caller.read(|tx| covered::copies(tx, &known.report.state.report_id))?;
    let row = |copy: &Receipt| {
        let title = format!("Copia del {}", time::date(copy.created_at.local_date()));
        let by = known.sheet.names.of(&copy.created_by);
        Item::new(place(&copy.parent.case_id, &copy.report_id, ""), title)
            .body(format!("Salen {} partes. La hizo {by}.", copy.field_ids.len()))
    };
    let name = match made.len() {
        0 => return Ok(html! {}),
        1 => "Ver la copia con partes cubiertas".into(),
        count => format!("Ver las {count} copias con partes cubiertas"),
    };
    Ok(ui::more(&name, ui::items(made.iter().map(row))))
}

/// `a, b y c`, for a few names.
fn listed(names: &[String]) -> String {
    const MOST: usize = 5;
    let names: Vec<String> = names.iter().map(|name| small(name)).collect();
    if names.len() > MOST {
        return format!("{} y {} partes más", names[..MOST].join(", "), names.len() - MOST);
    }
    together(&names, "y")
}

/// A report without files yet, or that did not come out.
fn waiting(caller: &Caller, known: &Known) -> Page {
    let (state, sheet) = (&known.report.state, &known.sheet);
    let page = page("Informe", &sheet.work.case_id, &sheet.work.title);
    if state.status != Status::Failed {
        return page.lead("Se está preparando. Casi siempre toma unos segundos.").body(html! {
            div id="estado" data-poll="2000" {
                p { "Puedes salir de esta página. El informe queda en la lista del caso." }
                (ui::btn(&sheet.href("informes"), "Volver a los informes"))
            }
        });
    }
    let code = state.safe_error_code.as_deref().unwrap_or("CASE_REPORT_EXECUTION_FAILED");
    page.lead("Este informe no salió.").body(html! {
        (ui::notice(Tone::Bad, "Qué pasó", error::explain(code).unwrap_or("Traza no pudo preparar los archivos.")))
        @if caller.can("report:create") {
            p { "El caso y sus datos siguen igual. Puedes emitirlo otra vez." }
            (ui::main_btn(&sheet.href("informes"), "Volver a emitirlo"))
        }
    })
}

/// The last part of the address of a file.
pub const fn address(kind: FileKind) -> &'static str {
    match kind {
        FileKind::Pdf => "pdf",
        FileKind::Html => "pagina",
        FileKind::Input => "datos",
        FileKind::Evidence => "soportes",
    }
}

async fn file(
    caller: Caller,
    headers: HeaderMap,
    Path((case, report, kind)): Path<(String, String, String)>,
) -> Out<Response> {
    let kind = FileKind::ALL.iter().copied().find(|one| address(*one) == kind);
    let missing = || Error::missing("NOT_FOUND", "Este informe no tiene ese archivo.");
    let kind = kind.ok_or_else(missing)?;
    let known = known(&caller, &case, &report)?;
    let copy = issued::open(&caller, &report, kind)?;
    let covered = known.report.state.template_code == COVERED;
    let name = file_name(covered, &known.then.title, known.report.revision, kind);
    Ok(download(copy, &name, &headers))
}
