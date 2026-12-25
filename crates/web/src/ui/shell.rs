//! What surrounds every page: the bar, the navigation and the foot. Whoever has come in finds the
//! parts of Traza. A visitor finds what is open and where to begin.

use maud::{Html, html};
use traza_kit::fmt;

use super::page::Section;
use crate::{Req, Via, Viewer, Welcome};

struct Entry {
    section: Section,
    href: &'static str,
    label: &'static str,
    permission: Option<&'static str>,
}

const fn entry(section: Section, href: &'static str, label: &'static str) -> Entry {
    Entry { section, href, label, permission: None }
}

const fn guarded(
    section: Section,
    href: &'static str,
    label: &'static str,
    permission: &'static str,
) -> Entry {
    Entry { section, href, label, permission: Some(permission) }
}

const MAIN: &[Entry] = &[
    entry(Section::Home, "/", "Inicio"),
    entry(Section::Buyers, "/customers", "Compradores"),
    entry(Section::Suppliers, "/suppliers", "Proveedores"),
    entry(Section::Screening, "/screening", "Verificar"),
    guarded(Section::Cases, "/cases", "Casos", "case:read"),
    entry(Section::Territory, "/markets", "Territorio"),
    entry(Section::Map, "/geo", "Mapa"),
    entry(Section::Atlas, "/sources", "Atlas de fuentes"),
];

const FOLLOW: &[Entry] = &[
    guarded(Section::Review, "/review-queue", "Por revisar", "case:read"),
    guarded(Section::Work, "/work", "Seguimiento", "entity:read"),
    guarded(Section::Research, "/investigations", "Investigaciones", "investigation:read"),
    guarded(Section::Scenarios, "/scenarios", "Escenarios", "case:read"),
    guarded(Section::Lists, "/lists", "Listas propias", "private_list:screen"),
];

const SETTINGS: Entry = entry(Section::Settings, "/ajustes", "Ajustes");

/// How many links fit at the bottom of a phone. The others open from "Más".
const ON_PHONES: usize = 4;

/// State of the connection to public sources, shown in the top bar.
pub struct Live {
    pub on: bool,
    pub label: String,
}

/// Service that tells the top bar how data is being read.
pub struct LiveStatus(pub Box<dyn Fn() -> Live + Send + Sync>);

/// Service that tells the foot of every page how many answers the viewer has not read.
pub struct HelpStatus(pub Box<dyn Fn(&Req) -> usize + Send + Sync>);

/// What every page says about the plan of the workspace, so nobody writes something they cannot
/// save nor finds out too late.
pub fn warning(viewer: &Viewer) -> Html {
    let told = |text: &str, href: &str, action: &str| {
        super::note(super::Tone::Warn, "", html! { (text) " " a href=(href) { (action) } })
    };
    match &viewer.news {
        Some(news) => told(&news.text, news.href, news.action),
        None if viewer.suspended => told(
            "Este espacio no tiene un plan activo. Puedes consultar todo, pero no guardar cambios.",
            "/suscripcion",
            "Ver los planes",
        ),
        None => html! {},
    }
}

/// What a visitor reads over made-up figures. Whoever has come in finds it in the bar.
pub fn made_up() -> Html {
    let text = "Las entidades, las empresas y las cifras de esta página son inventadas.";
    super::note(super::Tone::Warn, "", text)
}

pub fn brand() -> Html {
    html! { a.brand href="/" aria-label="Traza, inicio" { (logo()) span { "traza" } } }
}

fn logo() -> Html {
    Html::from_already_escaped_const(
        r##"<svg viewBox="0 0 32 32" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2.2"><path d="M15.400 3.200c6.800-1.100 13 3.500 13.300 10.400.2 7.300-4.900 14.500-12.700 14.400C8.400 27.900 3.400 22.300 3.600 15.500 3.900 9 8.900 4.200 15.400 3.200Z" opacity=".55"/><path d="M15.700 9c4.100-.7 7.600 2 7.600 5.800 0 4.300-3 8.100-7.600 8-4.200-.1-7-3.100-6.800-7 .2-3.600 3-6.200 6.800-6.800Z"/></g><path d="M1.500 27 30.500 5" stroke="#ff7dbd" stroke-width="3" stroke-dasharray="8 3 1.800 3" fill="none"/></svg>"##,
    )
}

/// The bar of whoever has come in.
pub fn bar(req: &Req, viewer: &Viewer) -> Html {
    let live = req.app.find::<LiveStatus>().map(|status| (status.0)());
    html! {
        header.bar {
            (brand())
            form.omni action="/search" method="get" role="search" aria-label="Todo Traza" {
                svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true" {
                    circle cx="7" cy="7" r="5.200" {} path d="m11 11 4 4" {}
                }
                input type="search" name="q" maxlength="120" autocomplete="off" spellcheck="false"
                    placeholder="Busca un caso, empresa, NIT, municipio o fuente"
                    aria-label="Buscar en Traza" role="combobox" aria-expanded="false"
                    aria-controls="sugerencias" aria-autocomplete="list";
                kbd aria-hidden="true" { "/" }
                div.suggest {}
            }
            div.side {
                @if let Some(live) = live {
                    a href="/datos" title="Cómo está leyendo datos Traza" {
                        (super::mark(if live.on { super::Mark::Full } else { super::Mark::Open }, ""))
                        span.who { (live.label) }
                    }
                }
                details.menu {
                    summary aria-label={ (initials(&viewer.name)) ", tu cuenta" } { (initials(&viewer.name)) }
                    div {
                        p { strong { (viewer.name) } br; (viewer.workspace) }
                        a href="/ajustes" { "Ajustes" }
                        a href="/team" { "Equipo" }
                        @if viewer.via == Via::Session {
                            form method="post" action="/salir" data-native { button type="submit" { "Cerrar sesión" } }
                        }
                    }
                }
            }
        }
    }
}

/// The bar of a visitor. A phone has no room for the parts, so they open from a menu.
pub fn front(req: &Req, welcome: &Welcome) -> Html {
    let here = |href: &str| {
        let rest = req.path.strip_prefix(href)?;
        (rest.is_empty() || rest.starts_with('/')).then_some("page")
    };
    let parts = html! {
        @for (href, label) in &welcome.parts { a href=(href) aria-current=[here(href)] { (label) } }
    };
    let (start, label) = &welcome.start;
    html! {
        header.bar.front {
            (brand())
            nav aria-label="Principal" { (parts) }
            div.side {
                a.enter href="/entrar" { "Entrar" }
                a.start href=(start) { (label) }
                details.menu {
                    summary { "Menú" }
                    div { (parts) a href="/entrar" { "Entrar" } }
                }
            }
        }
    }
}

/// The last lines of every page: how it is made, on what terms, and where to ask for help.
pub fn foot(req: Option<&Req>) -> Html {
    let member = req.filter(|req| req.viewer.is_some());
    let open = member.is_some() || req.is_some_and(|req| req.app.welcome().is_some());
    html! {
        div.foot {
            @if open { a href="/metodo" { "Método y límites" } }
            @if open && member.is_none() { a href="/seguridad" { "Seguridad" } }
            a href="/terminos" { "Términos" }
            a href="/privacidad" { "Privacidad" }
            @match member {
                Some(req) => (help(req)),
                None => a href="/terminos#contacto" { "Contacto" },
            }
        }
    }
}

/// Where to ask for help and where to say what should change, both about this very page.
fn help(req: &Req) -> Html {
    let unread = req.app.find::<HelpStatus>().map_or(0, |status| (status.0)(req));
    let own = req.path.starts_with("/support") || req.path.starts_with("/sugerencias");
    let about = |path: &str| {
        if own { path.to_owned() } else { link_with(path, "desde", &req.path) }
    };
    html! {
        a href=(about("/support")) {
            "Ayuda"
            @if unread > 0 {
                ", " (fmt::count(unread as i64, "respuesta sin leer", "respuestas sin leer"))
            }
        }
        a href=(about("/sugerencias")) { "Sugerir un cambio" }
    }
}

/// An address with one parameter more, whatever characters its value has.
pub fn link_with(path: &str, name: &str, value: &str) -> String {
    let query =
        url::form_urlencoded::Serializer::new(String::new()).append_pair(name, value).finish();
    let sign = if path.contains('?') { '&' } else { '?' };
    format!("{path}{sign}{query}")
}

fn initials(name: &str) -> String {
    let letters: String =
        name.split_whitespace().filter_map(|word| word.chars().next()).take(2).collect();
    if letters.is_empty() { "T".into() } else { letters.to_uppercase() }
}

pub fn rail(section: Section, viewer: &Viewer) -> Html {
    let visible = |entry: &&Entry| entry.permission.is_none_or(|needed| viewer.can(needed));
    let link = |entry: &Entry| {
        html! {
            li { a href=(entry.href) aria-current=[(entry.section == section).then_some("page")] { (entry.label) } }
        }
    };
    let rest = || {
        MAIN.iter()
            .filter(visible)
            .skip(ON_PHONES)
            .chain(FOLLOW.iter().filter(visible))
            .chain(std::iter::once(&SETTINGS))
    };
    html! {
        nav.rail aria-label="Principal" {
            ul {
                @for entry in MAIN.iter().filter(visible) { (link(entry)) }
                li.all {
                    details.menu {
                        summary data-here[rest().any(|entry| entry.section == section)] { "Más" }
                        ul { @for entry in rest() { (link(entry)) } }
                    }
                }
            }
            h2 { "Trabajo" }
            ul { @for entry in FOLLOW.iter().filter(visible) { (link(entry)) } }
            h2 { "Espacio de trabajo" }
            ul { (link(&SETTINGS)) }
        }
    }
}
