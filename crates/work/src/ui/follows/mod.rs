//! What a workspace follows and what is new in it.

mod button;
pub mod news;
mod one;

use serde::Deserialize;
use traza_access::{letters, safe_back};
use traza_db::Names;
use traza_kit::{Result, Str, choice, text::mentions, unchecked};
use traza_mail::mailer;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, on_paper, redirect,
    redirect_with,
    ui::{self, Column},
};

use super::listing;
use crate::follow::{self, HERE, Kind, NEWS, READ, Thing, href, look, made, news::Counts};

pub use button::Follows;

const EACH: usize = 50;

pub fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .form(HERE, begin)
        .page(NEWS, news::page)
        .page("/work/siguiendo/{thing}", one::page)
        .form("/work/siguiendo/{thing}/mirar", look_now)
        .form("/work/siguiendo/{thing}/seguir", join)
        .form("/work/siguiendo/{thing}/dejar", leave)
}

choice! {
    /// Whose things to show. Without it, those of whoever looks.
    enum Whose {
        Team = "equipo" => "Lo de todo el equipo",
    }
}

/// The name of the list. A copy of the workspace has what everybody follows.
pub fn title() -> &'static str {
    if on_paper() { "Lo que sigue el equipo" } else { "Lo que sigues" }
}

/// The links between what one person follows and what everybody does. Nobody needs them while
/// only that person follows something.
fn whose(current: Option<Whose>, things: &[Thing], me: &str) -> Html {
    let options =
        [(None, "Lo que sigo yo".into()), (Some(Whose::Team.as_str()), Whose::Team.label().into())];
    html! { @if shared(things, me) { (ui::chips("ver", current.map(Whose::as_str), &options)) } }
}

/// Whether somebody else also follows something.
fn shared(things: &[Thing], me: &str) -> bool {
    things.iter().flat_map(|thing| &thing.people).any(|person| person != me)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    q: Str<0, 120>,
    ver: Option<Whose>,
    pagina: Option<usize>,
}

/// What the button of a page sends.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Begin {
    tipo: Kind,
    clave: Str<1, 1500>,
    #[serde(default)]
    nombre: Str<0, 300>,
    volver: Option<Str<1, 2000>>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Asked, Begin, Nothing);

async fn list(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require(READ)?;
    let me = caller.viewer.principal.as_str();
    let made = made(&caller);
    Ok(caller.read(|tx| {
        let all = follow::things(tx, made)?;
        if all.is_empty() {
            let body = html! {
                section {
                    h2 { "Entérate el día en que algo cambie" }
                    p { "Abre lo que te importa y usa el botón Seguir. Traza lo mira cada mañana y te dice qué hay de nuevo, con su fuente." }
                    (ways())
                }
            };
            return listing(tx, title(), body);
        }
        let found: Vec<&Thing> = all
            .iter()
            .rev()
            .filter(|thing| asked.ver.is_some() || thing.has(me))
            .filter(|thing| asked.q.is_empty() || mentions(&thing.title, &asked.q))
            .collect();
        let pages = found.len().div_ceil(EACH).max(1);
        let page = asked.pagina.unwrap_or(1).clamp(1, pages);
        let shown = &found[(page - 1) * EACH..(page * EACH).min(found.len())];
        let (names, counts) = (tx.names()?, Counts::read(tx, made)?);
        let names = shared(&all, me).then_some(&names);
        let busy = shown.iter().any(|thing| thing.busy(tx.now()));
        let body = html! {
            @if !on_paper() { (reach(&caller)?) }
            (ui::swap_form(HERE, "#seguido", html! {
                @if let Some(whose) = asked.ver { (ui::hidden("ver", whose)) }
                div.filters { (ui::search("q", "Buscar").value(&asked.q).max(120).placeholder("Nombre o número")) }
            }))
            div id="seguido" .stack data-poll=[busy.then_some("3000")] {
                (whose(asked.ver, &all, me))
                @if !found.is_empty() { (table(shown, names, me, &counts)) (ui::pager_for(page, pages)) }
                @else if asked.q.is_empty() { p data-say { "Todavía no sigues nada. Mira lo que sigue el equipo o empieza con algo tuyo." } }
                @else { p data-say { "Nada coincide con «" (asked.q) "»." } }
            }
            @if !on_paper() {
                (ui::more("Cómo seguir algo más", html! {
                    p { "Abre lo que te importa y usa el botón Seguir." }
                    (ways())
                }))
            }
        };
        listing(tx, title(), body)
    })?)
}

/// The pages where each kind of thing can be followed.
fn ways() -> Html {
    let ways = [
        (
            "/customers",
            "Entidades y búsquedas",
            "Quién compra lo que vendes, sus contratos y los procesos que abre. También puedes seguir la búsqueda completa.",
        ),
        (
            "/suppliers",
            "Empresas",
            "Los contratos nuevos de un cliente, un aliado o un competidor, y las multas que recibe.",
        ),
        (
            "/customers/pagos",
            "Contratos",
            "Desde la página de una entidad se abre cada contrato, con sus pagos, sus cambios y sus garantías.",
        ),
        (
            "/markets/dinero",
            "Dinero público",
            "Cada reporte de gasto de un municipio o un departamento y los proyectos que empieza a pagar.",
        ),
    ];
    html! {
        ul.starts {
            @for (href, title, text) in ways { li { a href=(href) { strong { (title) } span { (text) } } } }
        }
    }
}

/// Where the news arrive, for whoever could get them by mail.
fn reach(caller: &Caller) -> Result<Html> {
    if mailer(&caller.app).is_none() {
        return Ok(html! {});
    }
    let reach = caller.read(letters::reach)?;
    Ok(html! {
        p {
            @match (&reach.address, reach.news) {
                (Some(address), true) => { "Las novedades te llegan a " strong { (address) } " desde las " (reach.hour) ":00. " }
                (Some(_), false) => "Hoy no recibes las novedades por correo. ",
                (None, _) => "Las novedades también pueden llegarte por correo. ",
            }
            a href="/ajustes/correos" { @if reach.address.is_some() { "Cambiar" } @else { "Decir a cuál" } }
        }
    })
}

/// With `names`, also who follows each one.
fn table(things: &[&Thing], names: Option<&Names>, me: &str, counts: &Counts) -> Html {
    let columns = ["Qué", "Novedades", "Última mirada"].into_iter();
    let columns = columns.chain(names.map(|_| "Quién lo sigue")).map(Column::new);
    let rows = things.iter().map(|thing| {
        let mut row = vec![
            ui::cell(html! {
                a href=(href(&thing.thing_id)) { (thing.title) }
                small { (thing.kind.label()) }
            }),
            ui::cell(counts.said(&thing.thing_id)),
            ui::cell(one::looked(thing)),
        ];
        row.extend(names.map(|names| ui::cell(followers(thing, names, me))));
        row
    });
    html! { (ui::table(columns).label("Lo que se sigue").rows(rows)) }
}

/// `Tú`, `Tú y Ana Cárdenas`, `Ana Cárdenas y 3 más`
fn followers(thing: &Thing, names: &Names, me: &str) -> String {
    // Whoever reads a copy may not be who took it.
    let me = if on_paper() { "" } else { me };
    let own = thing.has(me).then(|| "Tú".to_owned());
    let others = thing.people.iter().filter(|person| *person != me);
    let all: Vec<String> =
        own.into_iter().chain(others.map(|person| names.of(person).to_owned())).collect();
    match &all[..] {
        [] => "Nadie".into(),
        [one] => one.clone(),
        [one, two] => format!("{one} y {two}"),
        [one, rest @ ..] => format!("{one} y {} más", rest.len()),
    }
}

async fn begin(caller: Caller, Form(_, form): Form<Begin>) -> Out<Response> {
    let subject = form.tipo.subject(&form.clave)?;
    let made = made(&caller);
    let (id, new) =
        caller.write(|tx| follow::follow(tx, made, form.tipo, &subject, &form.nombre))?;
    if new {
        look::soon(&caller, &id);
    }
    let back = form.volver.as_deref().and_then(|text| safe_back(&caller.cfg.origin, text));
    Ok(redirect_with(back.unwrap_or_else(|| href(&id)), said(&caller)?))
}

/// What to expect from now on.
fn said(caller: &Caller) -> Result<String> {
    let reach = match mailer(&caller.app) {
        Some(_) => Some(caller.read(letters::reach)?),
        None => None,
    };
    let address = reach.filter(|reach| reach.news).and_then(|reach| reach.address);
    Ok(match address {
        Some(address) => {
            format!("Ya lo sigues. Te escribimos a {address} el día en que algo cambie.")
        }
        None => "Ya lo sigues. Lo que cambie aparece en Seguimiento.".into(),
    })
}

async fn join(caller: Caller, Path(id): Path<String>, Form(_, _): Form<Nothing>) -> Out<Response> {
    let made = made(&caller);
    caller.write(|tx| {
        follow::thing(tx, made, &id)?;
        follow::join(tx, &id)
    })?;
    Ok(redirect_with(href(&id), said(&caller)?))
}

async fn leave(caller: Caller, Path(id): Path<String>, Form(_, _): Form<Nothing>) -> Out<Response> {
    let made = made(&caller);
    let title = caller.write(|tx| {
        let thing = follow::thing(tx, made, &id)?;
        follow::leave(tx, &id)?;
        Ok(thing.title)
    })?;
    Ok(redirect_with(HERE, format!("Dejaste de seguir «{title}».")))
}

async fn look_now(
    caller: Caller,
    Path(id): Path<String>,
    Form(_, _): Form<Nothing>,
) -> Out<Response> {
    let made = made(&caller);
    if caller.write(|tx| look::ask(tx, made, &id))? {
        look::soon(&caller, &id);
    }
    Ok(redirect(href(&id)))
}
