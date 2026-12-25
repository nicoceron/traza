//! One thing that is followed: what is new in it, when it was looked at and who follows it.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, html, on_paper,
    ui::{self, Tone},
};

use super::{followers, news::told, title};
use crate::{
    follow::{
        self, HERE, Kind, READ, Thing, href, look, made,
        news::{Filter, News},
    },
    ui::{button, inner, words},
};

const EACH: usize = 60;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Asked {
    pagina: Option<usize>,
}
unchecked!(Asked);

/// Everything that the page draws.
struct Sheet {
    thing: Thing,
    news: Vec<News>,
    page: usize,
    pages: usize,
    names: Names,
    /// Some source has more than what Traza can compare.
    cut: bool,
    now: At,
}

pub(super) async fn page(
    caller: Caller,
    Path(id): Path<String>,
    Query(asked): Query<Asked>,
) -> Out<Page> {
    caller.require(READ)?;
    let made = made(&caller);
    let sheet = caller.read(|tx| {
        let thing = follow::thing(tx, made, &id)?;
        let filter = Filter { made, thing: Some(&id), ..Filter::default() };
        let pages = usize::try_from(filter.count(tx)?).unwrap_or_default().div_ceil(EACH).max(1);
        let page = asked.pagina.unwrap_or(1).clamp(1, pages);
        Ok(Sheet {
            news: filter.list(tx, (page - 1) * EACH, EACH)?,
            cut: look::cut(tx, &id)?,
            names: tx.names()?,
            now: tx.now(),
            thing,
            page,
            pages,
        })
    })?;
    let (thing, me) = (&sheet.thing, caller.viewer.principal.as_str());
    let mut page = inner(thing.title.as_str(), (HERE, title())).actions(html! {
        (ui::main_btn(&thing.href, open(thing.kind)))
        @if look::can(thing, sheet.now) { (button(&format!("{}/mirar", href(&id)), html! {}, "Mirar ahora", "")) }
        (follows(thing, me, &sheet))
    });
    if let Some(detail) = &thing.detail {
        page = page.lead(detail.as_str());
    }
    let busy = thing.busy(sheet.now);
    Ok(page.body(html! {
        div id="seguido" .stack.sections data-poll=[busy.then_some("2000")] {
            (state(&sheet, me))
            @if sheet.news.is_empty() {
                @if !busy { p { (quiet(thing)) } }
            } @else {
                (told(&sheet.news, sheet.now.local_date(), false))
                (ui::pager_for(sheet.page, sheet.pages))
            }
        }
    }))
}

fn open(kind: Kind) -> &'static str {
    match kind {
        Kind::Body => "Abrir la entidad",
        Kind::Contract => "Abrir el contrato",
        Kind::Company => "Abrir la empresa",
        Kind::Search => "Abrir la búsqueda",
        Kind::Place => "Abrir sus cuentas",
    }
}

fn follows(thing: &Thing, me: &str, sheet: &Sheet) -> Html {
    let action = format!("{}/dejar", href(&thing.thing_id));
    if !thing.has(me) {
        return button(&format!("{}/seguir", href(&thing.thing_id)), html! {}, "Seguir", "");
    }
    if thing.people.len() > 1 || sheet.news.is_empty() {
        return button(&action, html! {}, "Dejar de seguir", "");
    }
    // Nobody else follows it, so its news go away.
    html! {
        (ui::button_dialog("dejar", "Dejar de seguir", ""))
        (ui::dialog("dejar", "Dejar de seguir", html! {
            p { "Nadie más del equipo lo sigue, así que sus novedades se borran." }
            (button(&action, html! {}, "Dejar de seguir y borrarlas", "danger"))
        }))
    }
}

fn state(sheet: &Sheet, me: &str) -> Html {
    let thing = &sheet.thing;
    let next = if thing.paused {
        html! { "En pausa" }
    } else if thing.next_at <= sheet.now {
        html! { "En unos momentos" }
    } else {
        html! { (time::moment(thing.next_at)) }
    };
    let facts = [
        Some(("Última mirada", looked(thing))),
        (!on_paper()).then_some(("Próxima", next)),
        Some(("Quién lo sigue", html! { (followers(thing, &sheet.names, me)) })),
    ];
    html! {
        div.stack {
            @if thing.busy(sheet.now) { p.big data-say { "Traza lo está mirando por primera vez. Tarda unos segundos." } }
            @if thing.paused {
                (ui::notice(Tone::Warn, "Traza no lo está mirando", html! {
                    p { "Tu plan no tiene espacio para todo lo que sigue el equipo, y va primero lo que siguen desde hace más tiempo." }
                    div.row { (ui::small_btn("/planes", "Ver los planes")) }
                }))
            } @else if let Some(trouble) = &thing.trouble {
                (ui::notice(Tone::Warn, "La última vez no se pudo mirar", html! {
                    p { (trouble) " Traza vuelve a intentarlo sola." }
                }))
            }
            @if sheet.cut {
                (ui::notice(Tone::Info, "Hay más de lo que Traza puede comparar", html! {
                    p { "Puede que no veas todo lo nuevo. Sigue una búsqueda más precisa para no perderte nada." }
                }))
            }
            (ui::facts(facts.into_iter().flatten()))
        }
    }
}

fn quiet(thing: &Thing) -> &'static str {
    if thing.looked_at.is_none() {
        "Todavía no hay nada que comparar."
    } else if on_paper() {
        "Nada nuevo desde que se sigue."
    } else {
        "Nada nuevo desde que se sigue. Traza lo mira cada mañana."
    }
}

/// When it was last looked at, or why it was not.
pub(super) fn looked(thing: &Thing) -> Html {
    let now = At::now();
    html! {
        @if thing.paused { span.muted { "En pausa por el plan" } }
        @else if thing.busy(now) { "Mirando ahora" }
        @else {
            @match thing.looked_at {
                Some(at) => (words::moment(at)),
                None => span.muted { "Todavía no" },
            }
            @if thing.trouble.is_some() { small { "La última vez no se pudo" } }
        }
    }
}
