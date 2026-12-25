//! The list itself: why it exists, who answers for it, its reviews and its end.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Error, Identifier, Result, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html,
    ui::{self, Choice},
};

use super::{Frame, back, index::fields};
use crate::lists::{
    commands,
    erasure::{self, ErasureReceipt},
    model::{Basis, ChangeList, ListAction, ListName, ListStatus, Metadata, Reason},
    store,
};

pub fn routes() -> Routes {
    Routes::new()
        .page("/lists/{list}/datos", show)
        .form("/lists/{list}/datos", update)
        .form("/lists/{list}/revision", confirm)
        .form("/lists/{list}/retirar", retire)
}

/// People who can answer for a list.
pub(super) fn people(tx: &Tx) -> Result<Vec<Choice>> {
    let people = tx.people()?.into_iter();
    let works = people.filter(|person| person.principal_type != "internal_service");
    Ok(works.map(|person| Choice::new(person.principal_id, person.name)).collect())
}

async fn show(caller: Caller, Path(list): Path<String>) -> Out<Page> {
    let manages = caller.can("private_list:manage");
    let (frame, people, erased) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        let erased = if manages { erasure::receipts(tx, &list)? } else { Vec::new() };
        Ok((frame, people(tx)?, erased))
    })?;
    let card = &frame.card;
    let active = card.status == ListStatus::Active;
    Ok(frame.page(html! {
        div.split {
            div.stack {
                section {
                    h2 { "La lista" }
                    (ui::facts_lines([
                        ("Uso", html! { (card.metadata.purpose_code.label()) }),
                        ("Por qué se tienen estos datos", html! { (card.metadata.legal_basis) }),
                        ("Responde por ella", html! { (frame.names.of(&card.metadata.owner_id)) }),
                        ("Última revisión", html! { (time::date(card.reviewed_at.local_date())) }),
                        ("Próxima revisión", html! { (time::date(card.review_due_on)) }),
                        ("Se conserva hasta", html! { (time::date(card.metadata.retain_until)) }),
                    ]))
                    @if manages && frame.open_to_changes() {
                        (ui::more("Cambiar estos datos", ui::form(&frame.href("datos"), html! {
                            (ui::hidden("revision", card.revision))
                            (fields(Some(&card.metadata), people, &card.metadata.owner_id))
                            (ui::text("reason", "Por qué cambian").max(1000))
                            (ui::submit("Guardar los datos"))
                        })))
                    }
                }
                @if manages && !erased.is_empty() { (erasures(&frame, &erased)) }
            }
            @if manages && !frame.purged {
                aside.stack {
                    @if frame.open_to_changes() { (review(&frame)) }
                    @if active { (ending(&frame)) } @else { (removal(&frame)) }
                }
            }
        }
    }))
}

fn review(frame: &Frame) -> Html {
    html! {
        section {
            h2 { "Revisión" }
            p { "Confirma que la miraste completa y que sus entradas siguen siendo ciertas." }
            (ui::form(&frame.href("revision"), html! {
                (ui::hidden("revision", frame.card.revision))
                (ui::text("reason", "Qué revisaste").max(1000).placeholder("Todas las entradas con el área jurídica"))
                (ui::submit("Confirmar que está al día"))
            }))
        }
    }
}

fn ending(frame: &Frame) -> Html {
    html! {
        section {
            h2 { "Retirarla" }
            p { "Deja de compararse con los casos y no se puede volver a usar. Los casos que la piden quedan pendientes hasta que cambie su política." }
            (ui::button_dialog("retirar", "Retirar la lista", "danger"))
            (ui::dialog("retirar", "Retirar la lista", ui::form(&frame.href("retirar"), html! {
                p { "«" (frame.card.metadata.name) "» sale de uso para siempre. Si la necesitas después, crea otra." }
                (ui::hidden("revision", frame.card.revision))
                (ui::text("reason", "Por qué se retira").max(1000))
                div.row { button.btn.danger type="submit" { "Retirar la lista" } }
            })))
        }
    }
}

fn removal(frame: &Frame) -> Html {
    html! {
        section {
            h2 { "Borrar su contenido" }
            @if frame.expired() {
                p { "El plazo terminó. Puedes borrar las entradas y dejar solo la constancia de que existió." }
                (ui::btn(&frame.href("borrar"), "Ver qué se borraría"))
            } @else {
                p { "Se puede borrar después del " (time::date(frame.card.metadata.retain_until)) ", cuando termine su plazo." }
            }
        }
    }
}

fn erasures(frame: &Frame, receipts: &[ErasureReceipt]) -> Html {
    html! {
        section {
            h2 { "Personas y empresas borradas" }
            (ui::table(["Solicitud", "Cuándo", "Quién la atendió", "Comprobante"]).label("Personas y empresas borradas").rows(receipts.iter().map(|receipt| vec![
                ui::cell(html! { (receipt.request_reference) }),
                ui::cell(html! { (time::moment(receipt.removed_at)) }),
                ui::cell(html! { (frame.names.of(&receipt.removed_by)) }),
                ui::cell(html! { a href=(frame.href(&format!("entradas/{}/comprobante", receipt.entry_id))) { "Ver" } }),
            ])))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Data {
    revision: i64,
    name: ListName,
    legal_basis: Basis,
    owner_id: Identifier,
    review_cadence_days: i64,
    retain_until: NaiveDate,
    reason: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reasoned {
    revision: i64,
    reason: Reason,
}
unchecked!(Data, Reasoned);

async fn update(
    caller: Caller,
    Path(list): Path<String>,
    Form(key, form): Form<Data>,
) -> Out<Response> {
    caller.write(|tx| {
        // The use never changes, so the form does not ask for it.
        let purpose_code = store::get(tx, &list, None)?.metadata.purpose_code;
        let body = ChangeList {
            expected_revision: form.revision,
            action: ListAction::Update,
            metadata: Some(Metadata {
                name: form.name,
                purpose_code,
                legal_basis: form.legal_basis,
                owner_id: form.owner_id,
                review_cadence_days: form.review_cadence_days,
                retain_until: form.retain_until,
            }),
            reason: form.reason,
        };
        traza_kit::Check::check(&body).map_err(Error::from)?;
        commands::change(tx, &list, &body, &key)
    })?;
    Ok(back(&list, "datos", "Datos guardados"))
}

fn plain(form: Reasoned, action: ListAction) -> ChangeList {
    ChangeList { expected_revision: form.revision, action, metadata: None, reason: form.reason }
}

async fn confirm(
    caller: Caller,
    Path(list): Path<String>,
    Form(key, form): Form<Reasoned>,
) -> Out<Response> {
    let body = plain(form, ListAction::ConfirmReview);
    let done = caller.write(|tx| commands::change(tx, &list, &body, &key))?;
    let next = time::date(done.list.review_due_on);
    Ok(back(&list, "datos", format!("Revisión confirmada, la próxima es el {next}")))
}

async fn retire(
    caller: Caller,
    Path(list): Path<String>,
    Form(key, form): Form<Reasoned>,
) -> Out<Response> {
    let body = plain(form, ListAction::Retire);
    caller.write(|tx| commands::change(tx, &list, &body, &key))?;
    Ok(back(&list, "datos", "Lista retirada"))
}
