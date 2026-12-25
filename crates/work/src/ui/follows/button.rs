//! The button of the pages about something that can be followed.

use traza_access::ui::begin;
use traza_kit::{Result, text::excerpt};
use traza_mail::mailer;
use traza_web::{Caller, Follower, Html, Req, Topic, Via, html, ui};

use crate::follow::{self, HERE, Kind, READ, href, made};

pub struct Follows;

impl Follower for Follows {
    fn button(&self, caller: &Caller, topic: &Topic) -> Html {
        draw(caller, topic).unwrap_or_else(|error| {
            // Some places have no government of their own, so there is nothing to follow.
            if !error.is("FOLLOWED_INVALID") {
                tracing::warn!(code = error.code(), kind = topic.kind, "button not drawn");
            }
            html! {}
        })
    }
}

fn draw(caller: &Caller, topic: &Topic) -> Result<Html> {
    let kind = Kind::parse(topic.kind);
    if caller.visits() {
        // An account begins here and comes back to what they wanted to follow.
        let text = if mailer(&caller.app).is_some() { "Seguir por correo" } else { "Seguir" };
        return Ok(ui::btn(&begin(), text));
    }
    let Some(kind) = kind.filter(|_| caller.can(READ) && caller.viewer.via != Via::Bearer) else {
        return Ok(html! {});
    };
    let subject = kind.subject(topic.key)?;
    let made = made(caller);
    if let Some(id) = caller.read(|tx| follow::mine(tx, made, kind, &subject.key))? {
        return Ok(ui::btn(&href(&id), labels(kind).1));
    }
    Ok(ui::form(
        HERE,
        html! {
            (ui::hidden("tipo", kind))
            (ui::hidden("clave", topic.key))
            (ui::hidden("nombre", excerpt(topic.title, 280)))
            @if let Some(req) = Req::current() { (ui::hidden("volver", req.here())) }
            button.btn type="submit" { (labels(kind).0) }
        },
    ))
}

/// What the button says before and after. It names what it follows where the page is about more
/// than that.
fn labels(kind: Kind) -> (&'static str, &'static str) {
    match kind {
        Kind::Search => ("Seguir esta búsqueda", "Siguiendo esta búsqueda"),
        Kind::Place => ("Seguir su gasto", "Siguiendo su gasto"),
        Kind::Body | Kind::Contract | Kind::Company => ("Seguir", "Siguiendo"),
    }
}
