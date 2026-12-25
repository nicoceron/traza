//! Where a file comes from, what Traza did with it and what a person has to do about it.

use traza_db::Names;
use traza_kit::{fmt, time};
use traza_web::{
    Caller, Html, html, on_paper,
    ui::{self, Tone},
};

use super::{document::Opened, href, words};
use crate::{
    document::{Document, Quarantine, Reading, Source},
    inspect::Media,
    intake::unscanned,
};

/// Who brought it and to answer what.
pub(super) fn brought(opened: &Opened) -> Html {
    let document = opened.document();
    let day = time::date(document.uploaded_at.local_date());
    let Some(request) = &opened.request else {
        let who = opened.sheet.names.of(&document.uploaded_by);
        return html! { (words::size(document)) ". Lo subió " (who) " el " (day) "." };
    };
    let mut papers = request.requirements.documents.iter();
    let paper = papers.find(|paper| Some(&paper.document_key) == document.requirement_key.as_ref());
    let path = format!("solicitudes/{}", request.request_id);
    html! {
        (words::size(document)) ". "
        (request.recipient.organization) " lo entregó "
        @if let Some(paper) = paper { "como " (paper.label) " " }
        "en el formulario " a href=(href(&document.case_id, &path)) { (request.template_name) } "."
    }
}

/// What Traza is doing with the file, or what a person has to do about it.
pub(super) fn standing(opened: &Opened, caller: &Caller) -> Html {
    let document = opened.document();
    if words::working(document, opened.antivirus) {
        let (title, body) = match document.quarantine {
            Quarantine::DeletionPending => (
                "Eliminando el archivo",
                "Su nombre, su texto y los datos anotados ya se borraron. Falta borrar el archivo guardado.",
            ),
            Quarantine::Clean if opened.usable() => (
                "Leyendo el texto",
                "Ya puedes descargarlo. Cuando termine, podrás seleccionar aquí la frase que importa.",
            ),
            Quarantine::Clean => (
                "Esperando el antivirus",
                "Este archivo llegó antes de que hubiera antivirus. Podrás abrirlo cuando termine de revisarlo.",
            ),
            _ => (
                "Revisando el archivo",
                "Traza comprueba que sea lo que dice ser antes de dejarlo abrir. Toma unos segundos.",
            ),
        };
        return html! { div id="trabajando" data-poll="1500" { (ui::notice(Tone::Info, title, body)) } };
    }
    let reason = words::reason(&document.extraction.reason_code);
    match (document.quarantine, document.extraction.status) {
        (Quarantine::Infected, _) => ui::notice(
            Tone::Bad,
            "Este archivo trae un programa dañino",
            "Nadie puede abrirlo. Elimínalo y pídele otra copia a quien lo envió.",
        ),
        (Quarantine::ScanUnavailable, _) => unchecked_file(opened, caller),
        (Quarantine::Deleted, _) => removed(document, &opened.sheet.names),
        (_, Reading::NoTextLayer) => ui::notice(
            Tone::Info,
            "Este documento no trae texto",
            if on_paper() {
                "Parece una copia escaneada."
            } else {
                "Parece una copia escaneada. Descárgalo, mira lo que dice y escribe a mano la frase y el dato."
            },
        ),
        (_, Reading::Failed) => ui::notice(Tone::Warn, "Traza no pudo leer el texto", reason),
        _ => html! {},
    }
}

fn unchecked_file(opened: &Opened, caller: &Caller) -> Html {
    let document = opened.document();
    let code = document.scan.as_ref().map_or("", |scan| scan.reason_code.as_str());
    ui::notice(
        Tone::Warn,
        "Este archivo está sin revisar",
        html! {
            p { (words::reason(code)) }
            @if caller.can("case:write") {
                (ui::form(&opened.href("/revision"), html! {
                    (ui::hidden("version", document.revision))
                    div.row { button.btn.small type="submit" { "Revisarlo otra vez" } }
                }))
            }
        },
    )
}

/// The record that outlives a file.
fn removed(document: &Document, names: &Names) -> Html {
    let Some(deletion) = &document.deletion else { return html! {} };
    let erased = deletion.object_deleted_at.map(time::moment);
    html! {
        section {
            h2 { "Qué quedó de este documento" }
            p { "El archivo, su nombre, su texto y los datos anotados en él ya no existen en Traza. Este registro se conserva." }
            (ui::facts_lines([
                ("Lo eliminó", html! { (words::person(names, &deletion.requested_by)) ", " (time::moment(deletion.requested_at)) }),
                ("Por qué", html! { (deletion.reason) }),
                ("Archivo borrado", html! { (erased.as_deref().unwrap_or("Pendiente")) }),
            ]))
            @if let Some(plan) = &deletion.retention {
                p.muted { "Se eliminó porque terminó el plazo para conservarlo, el " (time::date(plan.retain_until.local_date())) "." }
            }
        }
    }
}

pub(super) fn details(opened: &Opened) -> Html {
    let document = opened.document();
    let checked = match &document.scan {
        Some(_) if unscanned(document) => "Se comprobó su formato, sin antivirus".into(),
        Some(scan) if document.quarantine == Quarantine::Clean => {
            format!("Sin virus, según {}, {}", scan.engine, time::moment(scan.scanned_at))
        }
        _ => document.quarantine.label().to_owned(),
    };
    let from = match document.provenance {
        Source::Own => document.provenance.label(),
        Source::Declared => "Lo entregó la otra empresa",
    };
    // Only a PDF has pages of its own.
    let pages = document.extraction.page_count.filter(|_| document.media_type == Media::Pdf);
    html! {
        section {
            h2 { "Sobre este archivo" }
            (ui::facts([
                ("De dónde salió", html! { (from) }),
                ("Recibido", html! { (time::moment(document.uploaded_at)) }),
                ("Revisión del archivo", html! { (checked) }),
            ]))
            @if let Some(pages) = pages { p.muted { "Tiene " (fmt::count(pages, "página", "páginas")) "." } }
            @if !opened.supports.is_empty() {
                p { "Responde a lo que pide la política en " (opened.supports.join(", ")) "." }
            }
            (ui::more("Historial y huella", html! {
                div.stack {
                    (past(opened))
                    p.muted { "Huella del archivo, para comprobar que nadie lo cambió." }
                    code style="overflow-wrap:anywhere" { (document.object.sha256) }
                }
            }))
        }
    }
}

fn past(opened: &Opened) -> Html {
    let history = &opened.history;
    let entries: Vec<_> = history
        .iter()
        .enumerate()
        .filter_map(|(index, version)| {
            let said = step(version, history.get(index + 1), &opened.sheet.names)?;
            Some((version.updated_at, html! { (said) }, None))
        })
        .collect();
    ui::history(&entries)
}

/// What a version changed. Steps that mean nothing to a person say nothing.
fn step(version: &Document, prior: Option<&Document>, names: &Names) -> Option<String> {
    let who = words::person(names, &version.updated_by);
    let Some(prior) = prior else { return Some(format!("Lo subió {who}")) };
    let checked = if unscanned(version) {
        "Se comprobó que es lo que dice ser, sin antivirus"
    } else {
        "El antivirus no encontró nada"
    };
    if version.quarantine == prior.quarantine {
        let said = match version.extraction.status {
            _ if version.scan != prior.scan => checked,
            Reading::Completed => "Traza leyó su texto",
            Reading::NoTextLayer => "Traza vio que no trae texto",
            Reading::Failed => "Traza no pudo leer su texto",
            _ => return None,
        };
        return Some(said.into());
    }
    match version.quarantine {
        Quarantine::Received => Some(format!("Lo mandó a revisar otra vez {who}")),
        Quarantine::Scanning => None,
        Quarantine::Clean => Some(checked.into()),
        Quarantine::Infected => Some("El antivirus encontró un programa dañino".into()),
        Quarantine::ScanUnavailable => Some("No se pudo revisar".into()),
        Quarantine::DeletionPending => Some(format!("Lo eliminó {who}")),
        Quarantine::Deleted => Some("Se borró el archivo guardado".into()),
    }
}
