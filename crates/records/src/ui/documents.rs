//! The documents of a case: what came in, what was read from it and what is still missing.

use traza_cases::{Cases, ui::Sheet};
use traza_kit::{Error, Result, fmt, time};
use traza_web::{
    Caller, Fault, Html, Out, Page, Path, Response, Routes, Upload,
    axum::{extract::DefaultBodyLimit, handler::Handler, routing::get},
    html, on_paper,
    ui::{self, Choice, Item},
};

use super::{
    back, files_form, href, kept, owners, proofs, proofs::Proofs, requests, values, words,
};
use crate::{
    Records,
    api::documents::{UPLOAD_BODY, arrived},
    declaration::{self, Declaration},
    document::{self, Document, DocumentView, Origin, Source},
    extraction::{self, ExtractionView},
    inspect::Media,
    intake::{self, Incoming, Team},
    request::{self, RequestView},
};

pub(super) fn routes() -> Routes {
    let room = DefaultBodyLimit::max(UPLOAD_BODY);
    Routes::new().route("/cases/{case}/documentos", get(overview).post(receive.layer(room)))
}

/// Files in sight before folding the older ones, so that the rest of the page stays near.
const SOME_FILES: usize = 10;
/// Noted values shown before asking for the complete list.
const SOME_VALUES: usize = 8;

/// Everything the page of a case shows about its documents.
struct Papers {
    sheet: Sheet,
    /// Files of the team and those the other company already handed in.
    files: Vec<DocumentView>,
    /// How many files the other company has uploaded without sending its answer.
    waiting: usize,
    /// How many it never sent and nobody may erase yet.
    left: usize,
    values: Vec<ExtractionView>,
    proofs: Proofs,
    requests: Vec<RequestView>,
    owners: Vec<Declaration>,
}

async fn overview(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let antivirus = caller.get::<Records>().antivirus.is_some();
    let papers = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let requests = request::of_case(tx, &case)?;
        let open = |file: &Document| {
            let mut from = requests.iter().filter(|view| view.open());
            from.any(|view| Some(&view.request.request_id) == file.request_id.as_ref())
        };
        let (mut files, mut waiting, mut left) = (Vec::new(), 0, 0);
        for view in document::of_case(tx, &case)? {
            if document::ours(tx, &view.document)? {
                files.push(view);
            } else if open(&view.document) && !view.document.quarantine.removed() {
                waiting += 1;
            } else if !view.document.quarantine.removed() {
                left += 1;
            }
        }
        Ok(Papers {
            values: extraction::of_case(tx, &case)?,
            proofs: Proofs::of(tx, &sheet.work)?,
            owners: declaration::of_case(tx, &case)?,
            // Without an order to keep them, those files are already on their way out.
            left: if intake::on_hold(tx, &case)? { left } else { 0 },
            requests,
            sheet,
            files,
            waiting,
        })
    })?;
    let body = html! {
        div.split {
            div.stack {
                (files(&papers, &caller, antivirus))
                (noted(&papers))
                (proofs::section(&papers.sheet, &papers.proofs, &papers.files, &caller))
                (requests::section(&papers.sheet, &papers.requests, &caller))
                (owners::section(&papers.sheet, &papers.owners, &caller))
            }
            @if caller.can("case:write") { aside { (adder(&case, antivirus)) } }
        }
    };
    Ok(papers.sheet.page(body).script("documentos.js"))
}

fn files(papers: &Papers, caller: &Caller, antivirus: bool) -> Html {
    let (gone, shown): (Vec<_>, Vec<_>) =
        papers.files.iter().partition(|view| view.document.quarantine.removed());
    // One or two older files are not worth a fold.
    let recent = if shown.len() > SOME_FILES + 2 { SOME_FILES } else { shown.len() };
    let older = (shown.len() - recent) as i64;
    let busy = papers.files.iter().any(|view| words::working(&view.document, antivirus));
    let write = caller.can("case:write");
    html! {
        section id="archivos" data-poll=[busy.then_some("2000")] data-also="soportes" {
            div.row.between {
                h2 { "Archivos" }
                @if write && !shown.is_empty() { (ui::small_btn("#subir", "Subir archivos")) }
            }
            @if shown.is_empty() {
                (ui::empty(
                    "Todavía no hay archivos",
                    "Sube un certificado, un contrato o una cotización, o pídele a la otra empresa que los entregue con un formulario.",
                    html! { @if write { (ui::btn("#subir", "Subir archivos")) } },
                ))
            } @else {
                (ui::items(shown[..recent].iter().map(|view| entry(papers, view, antivirus))))
                @if recent < shown.len() {
                    (ui::more(
                        &fmt::count(older, "archivo más antiguo", "archivos más antiguos"),
                        ui::items(shown[recent..].iter().map(|view| entry(papers, view, antivirus))),
                    ))
                }
            }
            @if papers.waiting > 0 {
                p.muted {
                    "La otra empresa ya subió " (fmt::count(papers.waiting as i64, "archivo", "archivos"))
                    " y todavía no ha enviado su respuesta. "
                    @if papers.waiting == 1 { "Lo verás" } @else { "Los verás" } " aquí cuando la envíe."
                }
            }
            @if papers.left > 0 {
                p.muted {
                    "La otra empresa no alcanzó a enviar " (fmt::count(papers.left as i64, "archivo", "archivos"))
                    ". Lo que no se envió se borrará cuando se levante la orden de conservar el caso."
                }
            }
            @if !gone.is_empty() {
                (ui::more(
                    &fmt::count(gone.len() as i64, "documento eliminado", "documentos eliminados"),
                    ui::items(gone.iter().map(|view| entry(papers, view, antivirus))),
                ))
            }
        }
    }
}

fn entry(papers: &Papers, view: &DocumentView, antivirus: bool) -> Item {
    let document = &view.document;
    let noted = papers
        .values
        .iter()
        .filter(|value| value.extraction.document_id == document.document_id)
        .count();
    let mut item = Item::new(href(&document.case_id, &document.document_id), view.title())
        .meta(words::size(document))
        .meta(html! {
            (brought(papers, document)) ", "
            span title=(time::moment(document.uploaded_at)) { (time::relative(document.uploaded_at, traza_kit::At::now())) }
        })
        .aside(words::file(document, antivirus));
    if noted > 0 {
        item = item.meta(fmt::count(noted as i64, "dato anotado", "datos anotados"));
    }
    item
}

fn brought(papers: &Papers, document: &Document) -> String {
    if document.origin == Origin::Team {
        return format!("Lo subió {}", papers.sheet.names.of(&document.uploaded_by));
    }
    let sender = papers
        .requests
        .iter()
        .find(|view| Some(&view.request.request_id) == document.request_id.as_ref())
        .map_or("la otra empresa", |view| view.request.recipient.organization.as_str());
    format!("Lo entregó {sender}")
}

fn noted(papers: &Papers) -> Html {
    let case = &papers.sheet.work.case_id;
    let total = papers.values.len();
    // What still needs someone goes first.
    let mut chosen: Vec<_> = papers.values.iter().collect();
    chosen.sort_by_key(|view| {
        let settled = view.extraction.review != traza_cases::citation::ExtractionReview::Unreviewed;
        (view.erased(), settled, std::cmp::Reverse(view.extraction.updated_at))
    });
    chosen.truncate(SOME_VALUES);
    if chosen.is_empty() && on_paper() {
        return html! {};
    }
    html! {
        section id="datos" {
            div.row.between {
                h2 { "Datos anotados" }
                @if total > SOME_VALUES {
                    (ui::small_btn(&href(case, "valores"), &format!("Ver los {} datos", fmt::int(total as i64))))
                }
            }
            @if chosen.is_empty() {
                p.muted { "Abre un archivo y selecciona la frase que importa. Queda guardada con su página exacta, y otra persona la revisa." }
            } @else {
                (values::table(case, &chosen, &papers.files, &papers.sheet.names))
            }
        }
    }
}

fn adder(case: &str, antivirus: bool) -> Html {
    let owners = [
        Choice::new(Source::Own.as_str(), "Es un registro de nuestro equipo")
            .hint("Un contrato firmado o una consulta que hicimos."),
        Choice::new(Source::Declared.as_str(), "Lo entregó la otra empresa")
            .hint("Vale como su palabra, no como un registro oficial."),
    ];
    let body = html! {
        (ui::file("archivo", "Archivo", &Media::accept(Media::ALL))
            .hint("PDF, Word, Excel, CSV, texto o fotos PNG y JPEG, de hasta 10 MB cada uno."))
        (ui::radios("origen", "De dónde salió", &owners, Source::Own.as_str()))
        (ui::submit("Subir"))
        ul.items data-envios hidden {}
    };
    html! {
        section id="subir" {
            h2 { "Subir archivos" }
            (files_form(&href(case, ""), None, body))
            @if !antivirus { p.muted { (words::UNSCANNED) } }
        }
    }
}

async fn receive(
    caller: Caller,
    Path(case): Path<String>,
    upload: Result<Upload, Fault>,
) -> Out<Response> {
    let upload = arrived(upload).map_err(|error| error.on("archivo"))?;
    let provenance = upload.text("origen").and_then(Source::parse);
    let provenance =
        provenance.ok_or_else(|| Error::validation(Some("origen".into()), "FIELD_REQUIRED"))?;
    let file = upload.file("archivo")?;
    let bearer = Team { caller: &caller, case_id: traza_cases::ident(&case)?, provenance };
    let file = Incoming::new(file).map_err(|error| error.on("archivo"))?;
    let view = intake::receive(&caller.app, &bearer, &file, &upload.key).await;
    let view = view.map_err(|error| error.on("archivo"))?;
    Ok(back(&case, "", &kept(&upload, view.title())))
}
