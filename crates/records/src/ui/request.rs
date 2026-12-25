//! One request: where it stands, what the other company answered and what follows.

use serde::Deserialize;
use traza_cases::{Cases, ui::Sheet, work::TaskStatus};
use traza_db::Tx;
use traza_kit::{At, Error, Note, Result, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html,
    ui::{self, Item, Tone},
};

use super::{
    back,
    chart::{DECLARED, chart},
    danger_form, href, inside, requests, words,
};
use crate::{
    chain::Chained,
    declaration::{self, SourceKind},
    document::{self, DocumentView, Reason},
    intake,
    request::{self, Request, Revoke, Status},
    submission::Submission,
    template::{AnswerKind, Asked},
    work,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/documentos/solicitudes/{request}", one)
        .form("/cases/{case}/documentos/solicitudes/{request}/anulacion", revoke)
        .form("/cases/{case}/documentos/solicitudes/{request}/tarea", conclude)
}

/// Everything the page of one request shows.
struct Opened {
    sheet: Sheet,
    request: Request,
    status: Status,
    answer: Option<Submission>,
    files: Vec<DocumentView>,
    /// The declaration of owners someone already made from the answer.
    declared: Option<String>,
    /// Someone ordered to preserve the case, so nothing of it is erased for now.
    held: bool,
}

fn find(tx: &Tx, case: &str, id: &str) -> Result<(Request, Status)> {
    let view = request::get(tx, id, None)?;
    if *view.request.case_id == *case {
        Ok((view.request, view.effective_status))
    } else {
        Err(Request::missing())
    }
}

fn open(tx: &Tx, cases: &Cases, case: &str, id: &str) -> Result<Opened> {
    let sheet = Sheet::open(tx, case, cases)?;
    let (request, status) = find(tx, case, id)?;
    let answer =
        if status == Status::Submitted { Some(request::submission(tx, id)?) } else { None };
    let sent = answer.iter().flat_map(|answer| &answer.documents);
    let files =
        sent.map(|file| document::get(tx, &file.document_id, None)).collect::<Result<_>>()?;
    let from_here = |item: &declaration::Declaration| {
        item.content.source.kind == SourceKind::Submission
            && item.content.source.reference_id == request.receipt_id
    };
    let declared = declaration::of_case(tx, case)?
        .into_iter()
        .find(from_here)
        .map(|item| item.declaration_id.to_string());
    let held = intake::on_hold(tx, case)?;
    Ok(Opened { sheet, request, status, answer, files, declared, held })
}

async fn one(caller: Caller, Path((case, id)): Path<(String, String)>) -> Out<Page> {
    let opened = caller.read(|tx| open(tx, caller.get::<Cases>(), &case, &id))?;
    let request = &opened.request;
    let live = matches!(opened.status, Status::Issued | Status::Opened);
    let revokes = live && caller.can("kyb:request");
    let actions = html! {
        @if revokes { (ui::button_dialog("anular", "Anular la solicitud", "")) }
    };
    let page = inside(&opened.sheet, &*request.template_name)
        .lead(
            html! { "Para " (request.recipient.name) ", de " (request.recipient.organization) "." },
        )
        .actions(actions);
    Ok(page.body(html! {
        div.split {
            div.stack {
                (standing(&opened, &caller))
                @match &opened.answer {
                    Some(answer) => (answered(&opened, answer, &caller)),
                    None => (requests::outline(&request.requirements)),
                }
            }
            aside.stack {
                (details(&opened))
                (task(&opened, &caller))
            }
        }
        @if revokes { (ui::dialog("anular", "Anular esta solicitud", farewell(&opened))) }
    }))
}

const KEPT: &str = "Lo que hayan escrito o subido sin enviar se borrará cuando se levante la orden de conservar el caso. Mientras tanto nadie puede verlo.";

fn standing(opened: &Opened, caller: &Caller) -> Html {
    let request = &opened.request;
    let day = |at: At| time::date(at.local_date());
    let again =
        href(&request.case_id, &format!("solicitudes/nueva?formulario={}", request.template_id));
    let retry = html! {
        @if requests::allowed(caller) { div.row { (ui::small_btn(&again, "Pedirlo otra vez")) } }
    };
    let who = opened.sheet.names.of(request.revoked_by.as_deref().unwrap_or_default());
    match opened.status {
        Status::Revoked => ui::notice(
            Tone::Warn,
            "La solicitud se anuló y el enlace ya no sirve",
            html! {
                p { (request.revocation_reason) }
                p.muted { "La anuló " (who) @if let Some(at) = request.revoked_at { ", " (time::moment(at)) } "." }
                @if opened.held { p { (KEPT) } }
                (retry)
            },
        ),
        Status::Expired => ui::notice(
            Tone::Warn,
            &format!("El enlace venció el {} sin respuesta", day(request.expires_at)),
            html! {
                p { @if opened.held { (KEPT) } @else { "Lo que hayan escrito o subido sin enviar se borró." } }
                (retry)
            },
        ),
        status => {
            // The last thing that happened is the one that stands out.
            let current = match status {
                Status::Issued => 0,
                Status::Opened => 1,
                _ => 3,
            };
            html! {
                (ui::steps(&["Enlace creado", "Lo abrieron", "Respondieron"], current))
                @if status != Status::Submitted {
                    p.muted {
                        "Traza no manda recordatorios. El enlace " (time::due(request.expires_at.local_date(), time::today()))
                        ". Si se pierde, anula esta solicitud y pídelo otra vez."
                    }
                }
            }
        }
    }
}

/// An answer as its question expects it.
pub(super) fn answer(asked: &Asked, value: &str) -> Html {
    let day = chrono::NaiveDate::parse_from_str(value, "%Y-%m-%d").ok();
    match (asked.kind, day) {
        _ if value.is_empty() => html! { span.muted { "Sin respuesta" } },
        (AnswerKind::Date, Some(day)) => html! { (time::date(day)) },
        _ => html! { span style="white-space:pre-line" { (value) } },
    }
}

fn answered(opened: &Opened, sent: &Submission, caller: &Caller) -> Html {
    let request = &opened.request;
    let case = &request.case_id;
    let asked = &request.requirements;
    let rows = asked.fields.iter().map(|field| {
        let value = sent.values.get(&field.field_id).map_or("", |value| value.as_str());
        (field.label.to_string(), answer(field, value))
    });
    let label = |key: &str| {
        let paper = asked.documents.iter().find(|paper| *paper.document_key == *key);
        paper.map_or_else(String::new, |paper| paper.label.to_string())
    };
    let files = sent.documents.iter().zip(&opened.files).map(|(file, view)| {
        Item::new(href(case, &file.document_id), view.title())
            .meta(label(&file.requirement_key))
            .meta(words::size(&view.document))
    });
    html! {
        @if !asked.fields.is_empty() {
            section { h2 { "Respuestas" } (ui::facts_lines(rows)) }
        }
        @if !asked.documents.is_empty() {
            section {
                h2 { "Documentos" }
                @if sent.documents.is_empty() { p.muted { "No entregaron archivos. Ninguno era obligatorio." } }
                @else { (ui::items(files)) }
            }
        }
        @if let Some(table) = &sent.ownership {
            section {
                h2 { "Dueños que declararon" }
                @if let Some(day) = sent.ownership_as_of { p.muted { "A la fecha del " (time::date(day)) "." } }
                (chart(table, &request.recipient.organization))
                p.muted { (DECLARED) }
                div.row {
                    @if let Some(id) = &opened.declared {
                        (ui::btn(&href(case, &format!("duenos/{id}")), "Ver la declaración de dueños"))
                    } @else if caller.can("case:write") {
                        (ui::btn(&href(case, &format!("duenos/nueva?solicitud={}", request.request_id)), "Guardarla en el caso para revisarla"))
                    }
                }
            }
        }
        section {
            h2 { "Firma" }
            p { (sent.signer_name) ", " (sent.signer_role) ", el " (time::moment(sent.submitted_at)) "." }
            blockquote.muted { (request.attestation_text) }
            p.muted { "Es la palabra de quien tenía el enlace. Traza no comprobó su identidad." }
        }
    }
}

fn details(opened: &Opened) -> Html {
    let request = &opened.request;
    let names = &opened.sheet.names;
    let ends = match opened.status {
        Status::Issued | Status::Opened => "El enlace vence",
        Status::Expired => "El enlace venció",
        Status::Submitted | Status::Revoked => "El enlace vencía",
    };
    let mut rows = vec![
        ("Lo que se les dijo", html! { (request.purpose) }),
        (
            "La pidió",
            html! { (names.of(&request.issued_by)) ", " (time::moment(request.issued_at)) },
        ),
        (ends, html! { (time::moment(request.expires_at)) }),
    ];
    if let Some(at) = request.first_opened_at {
        rows.push(("La abrieron", html! { (time::moment(at)) }));
    }
    if let Some(email) = &request.recipient.email {
        rows.push(("Correo", html! { (email.as_str()) }));
    }
    if let Some(receipt) = &request.receipt_id {
        rows.push(("Comprobante", html! { code { (receipt) } }));
    }
    html! { section { h2 { "Solicitud" } (ui::facts(rows)) } }
}

/// The task that waits for the answer. The receipt closes it as done, and nothing keeps it open
/// once no answer can come.
fn task(opened: &Opened, caller: &Caller) -> Html {
    let request = &opened.request;
    let Some(task) = opened.sheet.work.content.task(&request.task_id) else { return html! {} };
    let day = task.due_date.map(|day| time::due(day, time::today()));
    let closing = match opened.status {
        Status::Submitted => Some("Cerrar la tarea con el comprobante"),
        Status::Revoked | Status::Expired => Some("Cancelar la tarea"),
        _ => None,
    };
    html! {
        section {
            h2 { "Tarea del caso" }
            @if task.status != TaskStatus::Open {
                p.muted { "Está cerrada. " a href=(opened.sheet.href("tareas")) { "Ver las tareas" } }
            } @else {
                p { (task.title) }
                p.muted { "Es de " (opened.sheet.names.of(&task.owner)) @if let Some(day) = day { " y " (day) } "." }
                @if let Some(closing) = closing.filter(|_| caller.can("case:write")) {
                    (opened.sheet.form(&format!("documentos/solicitudes/{}/tarea", request.request_id), html! {
                        div.row { button.btn type="submit" { (closing) } }
                    }))
                } @else {
                    div.row { (ui::small_btn(&opened.sheet.href("tareas"), "Ver las tareas")) }
                }
            }
        }
    }
}

fn farewell(opened: &Opened) -> Html {
    let request = &opened.request;
    let when = if opened.held {
        "se borrará cuando se levante la orden de conservar el caso"
    } else {
        "se borra"
    };
    danger_form(
        &href(&request.case_id, &format!("solicitudes/{}/anulacion", request.request_id)),
        "Anular la solicitud",
        html! {
            p { "El enlace deja de servir de inmediato. Lo que la otra empresa escribió o subió y no ha enviado " (when) ". No se puede deshacer." }
            (ui::textarea("reason", "Por qué la anulas").max(2000).hint("Al menos 10 caracteres. Solo lo ve tu equipo."))
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Withdrawal {
    reason: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Closing {
    revision: i64,
}
unchecked!(Withdrawal, Closing);

async fn revoke(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Withdrawal>,
) -> Out<Response> {
    caller.write(|tx| {
        let (request, status) = find(tx, &case, &id)?;
        if status == Status::Revoked {
            return Ok(());
        }
        // The other company may have just opened its link, which is no reason to let it go on.
        let body = Revoke { expected_revision: request.revision, reason: form.reason };
        request::revoke(tx, &id, &body, &key).map(drop)
    })?;
    // Files that were never handed in go away now, not in the next round.
    work::sweep(&caller.app);
    Ok(back(&case, &format!("solicitudes/{id}"), "Solicitud anulada"))
}

async fn conclude(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Closing>,
) -> Out<Response> {
    let status = caller.write(|tx| {
        let (request, standing) = find(tx, &case, &id)?;
        let (status, receipt) = outcome(tx, &request, standing)?;
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let mut tasks = content.tasks.as_mut_slice().iter_mut();
            let task = tasks.find(|task| task.task_id == request.task_id).ok_or_else(|| {
                Error::missing("TASK_NOT_FOUND", "Esa tarea ya no está en el caso.")
            })?;
            task.status = status;
            task.receipt = Note::clip(&receipt);
            Ok(())
        })?;
        Ok(status)
    })?;
    let said = match status {
        TaskStatus::Done => "Tarea cerrada con el comprobante",
        _ => "Tarea cancelada",
    };
    Ok(back(&case, &format!("solicitudes/{id}"), said))
}

/// How the task of a request ends, and why.
fn outcome(tx: &Tx, request: &Request, standing: Status) -> Result<(TaskStatus, String)> {
    let form = &request.template_name;
    let day = |at: At| time::date(at.local_date());
    Ok(match standing {
        Status::Revoked => {
            let at = request.revoked_at.map_or_else(String::new, |at| format!(" el {}", day(at)));
            let why = &request.revocation_reason;
            (TaskStatus::Cancelled, format!("La solicitud «{form}» se anuló{at}. {why}"))
        }
        Status::Expired => {
            let at = day(request.expires_at);
            (TaskStatus::Cancelled, format!("El enlace de «{form}» venció el {at} sin respuesta."))
        }
        _ => {
            let answer = request::submission(tx, &request.request_id)?;
            let receipt = format!(
                "Comprobante {}. {} respondió «{form}» el {}.",
                answer.receipt_id,
                request.recipient.organization,
                time::moment(answer.submitted_at)
            );
            (TaskStatus::Done, receipt)
        }
    })
}
