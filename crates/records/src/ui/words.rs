//! How files, noted values and requests read: words and map symbols.

use traza_cases::citation::ExtractionReview;
use traza_db::Names;
use traza_web::{
    Html, html,
    ui::{self, Line, Mark},
};

use crate::{
    document::{Document, Quarantine, Reading},
    extraction::ExtractionView,
    intake::unscanned,
    judgement::Corroboration,
    proof::ProofState,
    request::Status,
};

/// Said wherever a file can be opened and this installation has no antivirus.
pub(super) const UNSCANNED: &str = "Esta instalación no tiene antivirus. Traza comprueba que cada archivo sea lo que dice ser y que no traiga macros, pero no busca virus.";

/// Whether Traza is still doing something with a file.
pub(super) fn working(document: &Document, antivirus: bool) -> bool {
    match document.quarantine {
        Quarantine::Received | Quarantine::Scanning | Quarantine::DeletionPending => true,
        Quarantine::Clean => {
            antivirus && unscanned(document)
                || matches!(
                    document.extraction.status,
                    Reading::NotStarted | Reading::Queued | Reading::Running
                )
        }
        _ => false,
    }
}

/// Where a file stands for someone who wants to use it.
pub(super) fn file(document: &Document, antivirus: bool) -> Html {
    let (mark, text) = match document.quarantine {
        Quarantine::Received | Quarantine::Scanning => (Mark::Half, "Revisando el archivo"),
        Quarantine::Infected => (Mark::Stop, "Bloqueado, tiene un virus"),
        Quarantine::ScanUnavailable => (Mark::Due, "Sin revisar"),
        Quarantine::DeletionPending => (Mark::Half, "Eliminando"),
        Quarantine::Deleted => (Mark::Stop, "Eliminado"),
        Quarantine::Clean if antivirus && unscanned(document) => {
            (Mark::Half, "Esperando el antivirus")
        }
        Quarantine::Clean => match document.extraction.status {
            Reading::NotStarted | Reading::Queued | Reading::Running => {
                (Mark::Half, "Leyendo el texto")
            }
            Reading::NoTextLayer | Reading::NotApplicable => (Mark::Full, "Listo, sin texto"),
            Reading::Failed => (Mark::Due, "No se pudo leer el texto"),
            _ => (Mark::Full, "Listo"),
        },
    };
    ui::mark(mark, text)
}

/// Why a file could not be checked or read, and what to do about it.
pub(super) fn reason(code: &str) -> &'static str {
    match code {
        "PDF_ENCRYPTED" => {
            "El PDF tiene contraseña. Pide una copia sin contraseña, o ábrelo y escribe a mano lo que necesitas."
        }
        "PDF_WITHOUT_PAGES" => "El PDF no tiene páginas. Pide que lo envíen de nuevo.",
        "PDF_PAGE_LIMIT" => {
            "El PDF tiene más de 200 páginas, que es lo máximo que Traza lee. Súbelo por partes o escribe a mano lo que necesitas."
        }
        "PDF_UNREADABLE" | "FILE_UNREADABLE" => {
            "El archivo está dañado o usa un formato que Traza no entiende. Descárgalo para comprobar que abre."
        }
        "EXTRACTION_TIMEOUT" => {
            "Leerlo tomaba demasiado tiempo y Traza se detuvo. Descárgalo y escribe a mano lo que necesitas."
        }
        "EXTRACTION_OUTPUT_LIMIT" => {
            "Al abrirlo ocupa mucho más de lo que Traza acepta. Descárgalo y escribe a mano lo que necesitas."
        }
        "STORED_OBJECT_UNAVAILABLE" => {
            "El archivo guardado no está o no es el mismo que se recibió. Avísale a quien administra Traza."
        }
        "FILE_STRUCTURE_INVALID" => "El archivo está dañado. Pide que lo envíen de nuevo.",
        "SCAN_LIMIT_EXCEEDED" => {
            "El archivo es más grande de lo que el antivirus acepta. Pide una versión liviana."
        }
        code if code.starts_with("SCANNER") => {
            "El antivirus no respondió. Mientras nadie lo revise, el archivo no se puede abrir."
        }
        _ => "Traza no pudo leerlo. Descárgalo y escribe a mano lo que necesitas.",
    }
}

/// What another person thinks of a noted value or a declaration.
pub(super) fn review(value: ExtractionReview) -> Html {
    let (line, text) = match value {
        ExtractionReview::Unreviewed => (Line::Review, "Por revisar"),
        ExtractionReview::Accepted => (Line::Verified, "Revisado"),
        ExtractionReview::Rejected => (Line::Excluded, "Rechazado"),
        ExtractionReview::NeedsInformation => (Line::Review, "Falta información"),
    };
    ui::line_with(line, text)
}

/// What someone decided when they reviewed something, as in `lo confirmó`.
pub(super) fn decided(review: ExtractionReview, it: &str) -> String {
    match review {
        ExtractionReview::Accepted => format!("{it} confirmó"),
        ExtractionReview::Rejected => format!("{it} rechazó"),
        ExtractionReview::NeedsInformation => "dijo que falta información".into(),
        ExtractionReview::Unreviewed => format!("{it} dejó sin revisar"),
    }
}

/// The same for a noted value, which nobody can review once its document is gone.
pub(super) fn noted(view: &ExtractionView) -> Html {
    if view.erased() { ui::mark(Mark::Stop, "Eliminado") } else { review(view.extraction.review) }
}

/// Whether other evidence says the same. Nothing when nobody compared it.
pub(super) fn corroboration(value: Corroboration) -> Html {
    match value {
        Corroboration::None => html! {},
        Corroboration::Agrees => ui::line_with(Line::Verified, value.label()),
        Corroboration::Contradicts => ui::line_with(Line::Excluded, value.label()),
    }
}

pub(super) fn request(status: Status) -> Html {
    let mark = match status {
        Status::Issued => Mark::Open,
        Status::Opened => Mark::Half,
        Status::Submitted => Mark::Full,
        Status::Revoked | Status::Expired => Mark::Stop,
    };
    ui::mark(mark, status.label())
}

pub(super) fn proof(state: ProofState) -> Html {
    let mark = match state {
        ProofState::Proposed => Mark::Due,
        ProofState::Accepted => Mark::Full,
        ProofState::Rejected | ProofState::Withdrawn => Mark::Stop,
    };
    ui::mark(mark, state.label())
}

/// Who did something. The holder of a link has no name: nobody checked who it was.
pub(super) fn person<'a>(names: &'a Names, id: &'a str) -> &'a str {
    if id.starts_with("kyb-request:") { "la otra empresa" } else { names.of(id) }
}

/// A file in a few words: `PDF, 1,2 MB`.
pub(super) fn size(document: &Document) -> String {
    let bytes = traza_kit::fmt::bytes(document.object.size_bytes);
    format!("{}, {bytes}", document.media_type.label())
}

/// A link that opens the mail program of the person with a message already written.
pub(super) fn mail(to: &str, subject: &str, body: &str) -> String {
    let part = |text: &str| crate::escaped(text);
    format!("mailto:{}?subject={}&body={}", part(to), part(subject), part(body))
}
