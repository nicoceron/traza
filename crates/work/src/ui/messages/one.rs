//! One notice: whom it tells, the messages that went out, a test and how it ends.

use traza_cases::Cases;
use traza_web::{
    Caller, Form, Html, Out, Path, Response,
    axum::response::IntoResponse as _,
    html, redirect, redirect_with,
    ui::{self, Mark},
};

use super::{HERE, MOST, Nothing, Notice, place, reason, sent, settings, target};
use crate::{
    ui::{button, words},
    webhook::{
        address::Courier,
        delivery, rule, send,
        subscription::{self, Reason},
    },
};

pub(super) async fn one(caller: Caller, Path(id): Path<String>) -> Out<Response> {
    let (cases, courier) = (caller.get::<Cases>(), caller.get::<Courier>());
    let (notice, addresses, recent, names, rule) = caller.read(|tx| {
        let rule = subscription::rule_of(tx, &id)?;
        let notice = Notice::open(tx, cases, &id)?;
        let recent = delivery::recent(tx, Some(&id), MOST)?;
        Ok((notice, courier.addresses(tx)?, recent, tx.names()?, rule))
    })?;
    if let Some(rule) = rule {
        return Ok(redirect(place(&rule)));
    }
    let ended = if notice.ended { "Retirado" } else { "Activo" };
    Ok(settings(&notice.title)
        .crumb(HERE, "Avisos automáticos")
        .actions(html! {
            @if !notice.ended {
                (button(&format!("{}/probar", place(&id)), html! {}, "Enviar un mensaje de prueba", "main"))
                (ui::button_dialog("retirar", "Retirar", "danger"))
            }
        })
        .body(html! {
            (ui::facts([
                ("Estado", ui::mark(if notice.ended { Mark::Stop } else { Mark::Full }, ended)),
                ("Cuándo avisa", html! { (notice.topic.label()) }),
                ("De qué casos", notice.about()),
                ("Va a", html! { (target(&notice.endpoint, &addresses)) }),
                ("Lo creó", html! { (names.of(&notice.created_by)) ", " (words::moment(notice.created_at)) }),
            ]))
            @if recent.is_empty() { p { "Todavía no ha salido ningún mensaje." } } @else { (sent(&recent)) }
            @if !notice.ended { (retiring(&id)) }
        })
        .into_response())
}

fn retiring(id: &str) -> Html {
    let body = html! {
        p { "Desde ahora no sale ningún mensaje más y el secreto deja de servir. No se puede deshacer." }
        (reason("Por qué lo retiras"))
        div.row { button.btn.danger type="submit" { "Retirar el aviso" } }
    };
    ui::dialog("retirar", "Retirar el aviso", ui::form(&format!("{}/retirar", place(id)), body))
}

pub(super) async fn retire(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Reason>,
) -> Out<Response> {
    caller.write(|tx| match rule::get(tx, &id) {
        Ok(_) => rule::revoke(tx, &id, &form.reason),
        Err(_) => subscription::revoke(tx, &id, &form.reason, &key).map(|_| ()),
    })?;
    Ok(redirect_with(place(&id), "Aviso retirado"))
}

pub(super) async fn test(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, _): Form<Nothing>,
) -> Out<Response> {
    let tried = send::try_out(&caller.app, &caller.actor, &id).await?;
    let said = match (tried.accepted, tried.status) {
        (true, _) => "La dirección recibió el mensaje de prueba".to_owned(),
        (false, Some(status)) => format!("La dirección lo rechazó con el código {status}"),
        (false, None) => "La dirección no respondió".to_owned(),
    };
    Ok(redirect_with(place(&id), said))
}
