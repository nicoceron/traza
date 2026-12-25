//! One message: what it says, every attempt to deliver it and sending it once more.

use traza_cases::{Cases, ui::href, work::Revision};
use traza_db::Names;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, html, redirect_with,
    ui::{self, Column},
};

use super::{HERE, Notice, place, reason, settings, state, target, why};
use crate::webhook::{
    address::{Address, Courier},
    delivery::{self, Delivery, Outcome, REDRIVES, State},
    subscription::{self, Reason},
};

pub(super) async fn message(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (cases, courier) = (caller.get::<Cases>(), caller.get::<Courier>());
    let (delivery, text, attempts, notice, addresses, case, names) = caller.read(|tx| {
        let (delivery, text) = delivery::message(tx, &id)?;
        let of = subscription::rule_of(tx, &delivery.subscription_id)?;
        let notice = Notice::open(tx, cases, of.as_deref().unwrap_or(&delivery.subscription_id))?;
        let case = cases.get(tx, &delivery.case_id, None)?;
        let attempts = delivery::attempts(tx, &id)?;
        Ok((delivery, text, attempts, notice, courier.addresses(tx)?, case, tx.names()?))
    })?;
    let again = delivery.state == State::Dead && delivery.redrives < REDRIVES && !notice.ended;
    Ok(settings(delivery.event_type.label())
        .crumb(HERE, "Avisos automáticos")
        .crumb(place(&notice.id), notice.title.as_str())
        .actions(html! { @if again { (ui::button_dialog("enviar", "Enviar otra vez", "main")) } })
        .body(html! {
            (facts(&delivery, &notice, &addresses, &case, &names))
            @if !attempts.is_empty() {
                section {
                    h2 { "Intentos" }
                    (ui::table([Column::new("Cuándo"), Column::new("Qué pasó")]).label("Intentos").rows(attempts.iter().map(tried)))
                }
            }
            section {
                h2 { "Qué dice el mensaje" }
                pre tabindex="0" { (text) }
                div.row { (ui::copy(&text, "Copiar el mensaje")) }
            }
            @if again { (resending(&id)) }
        }))
}

fn facts(
    delivery: &Delivery,
    notice: &Notice,
    addresses: &[Address],
    case: &Revision,
    names: &Names,
) -> Html {
    let about = match &delivery.change {
        Some(change) => format!("/changes/{}", change.change_id),
        None => format!("{}/{}", href(&case.case_id, "historial"), delivery.revision),
    };
    ui::facts([
        (
            "Estado",
            html! {
                (state(delivery))
                @if let Some(code) = &delivery.last_error { small { (why(code)) } }
            },
        ),
        ("Caso", html! { a href=(href(&case.case_id, "")) { (case.title) } }),
        (
            "Sobre",
            html! { a href=(about) {
                @if delivery.change.is_some() { "El cambio encontrado" } @else { "La versión " (delivery.revision) " del caso" }
            } },
        ),
        ("Va a", html! { (target(&notice.endpoint, addresses)) }),
        ("Creó el aviso", html! { (names.of(&notice.created_by)) }),
    ])
}

fn tried(attempt: &delivery::Attempt) -> Vec<ui::Cell> {
    let what = html! {
        (attempt.outcome.label())
        @if let Some(status) = attempt.http_status { small { "Respondió con el código " (status) } }
        @if let (Some(code), true) = (&attempt.error_code, attempt.outcome != Outcome::Rejected) {
            small { (why(code)) }
        }
    };
    vec![ui::cell(html! { (traza_kit::time::moment(attempt.started_at)) }), ui::cell(what)]
}

fn resending(id: &str) -> Html {
    let body = html! {
        p { "Sale el mismo mensaje, con el mismo código, hasta cinco veces más." }
        (reason("Qué cambió para que ahora sí llegue"))
        (ui::submit("Enviar otra vez"))
    };
    let action = format!("{HERE}/mensajes/{id}/enviar");
    ui::dialog("enviar", "Enviar otra vez", ui::form(&action, body))
}

pub(super) async fn again(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Reason>,
) -> Out<Response> {
    caller.write(|tx| delivery::redrive(tx, &id, &form.reason, &key))?;
    Ok(redirect_with(format!("{HERE}/mensajes/{id}"), "Traza lo envía otra vez"))
}
