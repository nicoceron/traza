use axum::response::{IntoResponse, Response};
use http::StatusCode;
use maud::{DOCTYPE, Html, ToHtml, html};
use traza_kit::{At, Error, Kind, fmt, time};

use crate::{Req, assets};

/// Where a page lives in the navigation.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Section {
    Home,
    Buyers,
    Suppliers,
    Screening,
    Cases,
    Territory,
    Map,
    Atlas,
    Work,
    Review,
    Research,
    Scenarios,
    Lists,
    Settings,
    /// Outside the navigation.
    None,
}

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
    guarded(Section::Work, "/work", "Seguimiento", "case:read"),
    guarded(Section::Research, "/investigations", "Investigaciones", "investigation:read"),
    guarded(Section::Scenarios, "/scenarios", "Escenarios", "case:read"),
    guarded(Section::Lists, "/lists", "Listas propias", "private_list:screen"),
];

const SETTINGS: Entry = entry(Section::Settings, "/ajustes", "Ajustes");

/// How many links fit at the bottom of a phone. The others open from "Más".
const ON_PHONES: usize = 4;

/// A source a page relies on, shown in its margin with its cut-off.
#[derive(Debug, Clone)]
pub struct Origin {
    pub name: String,
    pub href: Option<String>,
    pub at: Option<At>,
    pub note: Option<String>,
}

impl Origin {
    pub fn new(name: impl Into<String>) -> Self {
        Self { name: name.into(), href: None, at: None, note: None }
    }
    #[must_use]
    pub fn href(mut self, href: impl Into<String>) -> Self {
        self.href = Some(href.into());
        self
    }
    /// When Traza read the source.
    #[must_use]
    pub fn at(mut self, at: At) -> Self {
        self.at = Some(at);
        self
    }
    #[must_use]
    pub fn note(mut self, note: impl Into<String>) -> Self {
        self.note = Some(note.into());
        self
    }
}

/// State of the connection to public sources, shown in the top bar.
pub struct Live {
    pub on: bool,
    pub label: String,
}

/// Service that tells the top bar how data is being read.
pub struct LiveStatus(pub Box<dyn Fn() -> Live + Send + Sync>);

/// Service that tells the foot of every page how many answers the viewer has not read.
pub struct HelpStatus(pub Box<dyn Fn(&Req) -> usize + Send + Sync>);

/// A full page. Handlers return it and the layout adds the rest.
pub struct Page {
    title: String,
    section: Section,
    heading: bool,
    lead: Option<Html>,
    crumbs: Vec<(String, String)>,
    actions: Option<Html>,
    body: Html,
    origins: Vec<Origin>,
    plain: bool,
    scripts: Vec<&'static str>,
    styles: Vec<&'static str>,
    status: StatusCode,
    description: Option<String>,
}

impl Page {
    pub fn new(title: impl Into<String>, section: Section) -> Self {
        Self {
            title: title.into(),
            section,
            heading: true,
            lead: None,
            crumbs: Vec::new(),
            actions: None,
            body: html! {},
            origins: Vec::new(),
            plain: false,
            scripts: Vec::new(),
            styles: Vec::new(),
            status: StatusCode::OK,
            description: None,
        }
    }

    /// One sentence that says what this page is for or what it found.
    #[must_use]
    pub fn lead(mut self, lead: impl ToHtml) -> Self {
        // An amount never parts from its sign at the end of a line.
        let lead = lead.to_html().into_string();
        let lead = lead.replace("$ ", "$\u{a0}").replace(" %", "\u{a0}%");
        self.lead = Some(Html::from_already_escaped(lead));
        self
    }
    /// A parent page.
    #[must_use]
    pub fn crumb(mut self, href: impl Into<String>, label: impl Into<String>) -> Self {
        self.crumbs.push((href.into(), label.into()));
        self
    }
    /// Buttons beside the heading.
    #[must_use]
    pub fn actions(mut self, actions: impl ToHtml) -> Self {
        self.actions = Some(actions.to_html());
        self
    }
    #[must_use]
    pub fn body(mut self, body: impl ToHtml) -> Self {
        self.body = body.to_html();
        self
    }
    /// A source this page relies on.
    #[must_use]
    pub fn origin(mut self, origin: Origin) -> Self {
        self.origins.push(origin);
        self
    }
    #[must_use]
    pub fn origins(mut self, origins: impl IntoIterator<Item = Origin>) -> Self {
        self.origins.extend(origins);
        self
    }
    /// Without navigation: sign-in, shared reports, external portal, legal texts.
    #[must_use]
    pub fn plain(mut self) -> Self {
        self.plain = true;
        self
    }
    /// The body brings its own `h1`.
    #[must_use]
    pub fn no_heading(mut self) -> Self {
        self.heading = false;
        self
    }
    #[must_use]
    pub fn script(mut self, asset: &'static str) -> Self {
        self.scripts.push(asset);
        self
    }
    #[must_use]
    pub fn style(mut self, asset: &'static str) -> Self {
        self.styles.push(asset);
        self
    }
    #[must_use]
    pub fn status(mut self, status: StatusCode) -> Self {
        self.status = status;
        self
    }
    /// Text for search engines and link previews.
    #[must_use]
    pub fn description(mut self, text: impl Into<String>) -> Self {
        self.description = Some(text.into());
        self
    }

    fn head(&self) -> Html {
        html! {
            div.head {
                @if !self.crumbs.is_empty() {
                    nav.crumbs aria-label="Ruta" {
                        @for (href, label) in &self.crumbs { a href=(href) { (label) } }
                    }
                }
                h1 tabindex="-1" { (self.title) }
                @if let Some(lead) = &self.lead { p.lead { (lead) } }
                @if let Some(actions) = &self.actions { div.row.actions { (actions) } }
            }
        }
    }

    /// Provenance in the sheet margin, as on a printed map.
    fn margin(&self) -> Html {
        html! {
            footer.margin {
                @if !self.origins.is_empty() {
                    div {
                        strong { "Fuentes de esta página" }
                        ul {
                            @for origin in &self.origins {
                                li {
                                    @match &origin.href {
                                        Some(href) if href.starts_with('/') => a href=(href) { (origin.name) },
                                        Some(href) => a href=(href) rel="noopener noreferrer" target="_blank" { (origin.name) },
                                        None => (origin.name),
                                    }
                                    @if let Some(at) = origin.at { ", leída el " (time::moment(at)) }
                                    @if let Some(note) = &origin.note { ". " (note) }
                                }
                            }
                        }
                    }
                }
                div.foot {
                    a href="/metodo" { "Método y límites" }
                    a href="/terminos" { "Términos" }
                    a href="/privacidad" { "Privacidad" }
                    (help())
                }
            }
        }
    }

    fn render_with(&self, req: Option<&Req>) -> Html {
        let viewer = req.and_then(|req| req.viewer.as_ref());
        let flash = req.and_then(|req| req.flash.as_ref());
        let path = req.map(|req| req.path.as_str()).unwrap_or_default();
        let title =
            if self.title == "Traza" { "Traza".into() } else { format!("{} | Traza", self.title) };
        html! {
            (DOCTYPE)
            html lang="es-CO" {
                head {
                    meta charset="utf-8";
                    meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover";
                    title { (title) }
                    @if let Some(text) = &self.description { meta name="description" content=(text); }
                    meta name="theme-color" content="#14342b";
                    link rel="icon" href="/icono.svg" type="image/svg+xml";
                    link rel="manifest" href="/site.webmanifest";
                    link rel="preload" href=(assets::url("archivo.woff2")) as="font" type="font/woff2" crossorigin;
                    link rel="stylesheet" href=(assets::url("traza.css"));
                    @for style in &self.styles { link rel="stylesheet" href=(assets::url(style)); }
                    script type="module" src=(assets::url("traza.js")) {}
                    @for script in &self.scripts { script type="module" src=(assets::url(script)) {} }
                }
                body {
                    a.skip href="#contenido" { "Saltar al contenido" }
                    @if self.plain {
                        div.plain {
                            header.bar { (brand()) }
                            main id="contenido" {
                                @if self.heading { (self.head()) }
                                (self.body)
                            }
                            (self.margin())
                        }
                    } @else {
                        div.shell {
                            (bar(req))
                            (rail(self.section, viewer))
                            div.sheet {
                                div.ruler aria-hidden="true" {}
                                main id="contenido" {
                                    @if let Some(viewer) = viewer
                                        && !path.starts_with("/suscripcion") { (warning(viewer)) }
                                    @if self.heading { (self.head()) }
                                    (self.body)
                                }
                                (self.margin())
                            }
                        }
                    }
                    @if let Some(flash) = flash {
                        div.flash role="status" {
                            span { (flash.0) }
                            button type="button" data-dismiss { "Cerrar" }
                        }
                    }
                }
            }
        }
    }
}

impl IntoResponse for Page {
    fn into_response(self) -> Response {
        let req = Req::current();
        (self.status, self.render_with(req.as_deref())).into_response()
    }
}

/// What every page says about the plan of the workspace, so nobody writes something they cannot
/// save nor finds out too late.
fn warning(viewer: &crate::Viewer) -> Html {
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

fn brand() -> Html {
    html! { a.brand href="/" aria-label="Traza, inicio" { (logo()) span { "traza" } } }
}

fn logo() -> Html {
    Html::from_already_escaped_const(
        r##"<svg viewBox="0 0 32 32" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="2.2"><path d="M15.400 3.200c6.800-1.100 13 3.500 13.300 10.400.2 7.300-4.900 14.500-12.700 14.400C8.400 27.900 3.400 22.300 3.600 15.500 3.900 9 8.900 4.200 15.400 3.200Z" opacity=".55"/><path d="M15.700 9c4.100-.7 7.600 2 7.600 5.800 0 4.300-3 8.100-7.600 8-4.200-.1-7-3.100-6.800-7 .2-3.600 3-6.200 6.800-6.800Z"/></g><path d="M1.500 27 30.500 5" stroke="#ff7dbd" stroke-width="3" stroke-dasharray="8 3 1.800 3" fill="none"/></svg>"##,
    )
}

fn bar(req: Option<&Req>) -> Html {
    let viewer = req.and_then(|req| req.viewer.as_ref());
    let live = req.and_then(|req| req.app.find::<LiveStatus>()).map(|status| (status.0)());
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
                @match viewer {
                    Some(viewer) => {
                        details.menu {
                            summary aria-label={ (initials(&viewer.name)) ", tu cuenta" } { (initials(&viewer.name)) }
                            div {
                                p { strong { (viewer.name) } br; (viewer.workspace) }
                                a href="/ajustes" { "Ajustes" }
                                a href="/team" { "Equipo" }
                                @if viewer.via == crate::Via::Session {
                                    form method="post" action="/salir" data-native { button type="submit" { "Cerrar sesión" } }
                                }
                            }
                        }
                    }
                    None => a href="/entrar" { "Entrar" },
                }
            }
        }
    }
}

/// Where to ask for help and where to say what should change, both about this very page.
fn help() -> Html {
    let req = Req::current();
    let member = req.as_deref().filter(|req| req.viewer.is_some());
    let unread = member.and_then(|req| Some((req.app.find::<HelpStatus>()?.0)(req)));
    let unread = unread.filter(|unread| *unread > 0);
    let about = |path: &str| {
        let own =
            |req: &&Req| req.path.starts_with("/support") || req.path.starts_with("/sugerencias");
        let page = member.filter(|req| !own(req));
        page.map_or_else(|| path.to_owned(), |req| link_with(path, "desde", &req.path))
    };
    html! {
        a href=(about("/support")) {
            "Ayuda"
            @if let Some(unread) = unread {
                ", " (fmt::count(unread as i64, "respuesta sin leer", "respuestas sin leer"))
            }
        }
        @if member.is_some() { a href=(about("/sugerencias")) { "Sugerir un cambio" } }
    }
}

/// An address with one parameter, whatever characters its value has.
fn link_with(path: &str, name: &str, value: &str) -> String {
    let query =
        url::form_urlencoded::Serializer::new(String::new()).append_pair(name, value).finish();
    format!("{path}?{query}")
}

fn initials(name: &str) -> String {
    let letters: String =
        name.split_whitespace().filter_map(|word| word.chars().next()).take(2).collect();
    if letters.is_empty() { "T".into() } else { letters.to_uppercase() }
}

fn rail(section: Section, viewer: Option<&crate::Viewer>) -> Html {
    let visible = |entry: &&Entry| {
        entry.permission.is_none_or(|needed| viewer.is_some_and(|viewer| viewer.can(needed)))
    };
    let link = |entry: &Entry| {
        html! {
            li { a href=(entry.href) aria-current=[(entry.section == section).then_some("page")] { (entry.label) } }
        }
    };
    let settings = viewer.map(|_| &SETTINGS);
    let rest = || {
        MAIN.iter()
            .filter(visible)
            .skip(ON_PHONES)
            .chain(FOLLOW.iter().filter(visible))
            .chain(settings)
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
            @if viewer.is_some() {
                h2 { "Trabajo" }
                ul { @for entry in FOLLOW.iter().filter(visible) { (link(entry)) } }
                h2 { "Espacio de trabajo" }
                ul { (link(&SETTINGS)) }
            }
        }
    }
}

/// Says what went wrong and what to do next.
pub fn fault_page(error: &Error, trace: &str) -> Response {
    let paid = error.code().starts_with("PLAN_") || error.is("SUBSCRIPTION_REQUIRED");
    let (title, next) = match error.kind() {
        _ if paid => ("El plan no alcanza para esto", "Lo que ya guardaron sigue como estaba."),
        Kind::NotFound => ("No está aquí", "Revisa la dirección o búscalo arriba."),
        Kind::Forbidden => {
            ("No tienes acceso", "Pide a quien administra el espacio que cambie tu rol.")
        }
        Kind::Unauthorized => ("Tu sesión terminó", "Entra de nuevo para continuar."),
        Kind::RateLimited => ("Vas muy rápido", "Espera un momento y vuelve a intentarlo."),
        Kind::Unavailable => {
            ("No está disponible en este momento", "Intenta de nuevo en unos minutos.")
        }
        Kind::Conflict => {
            ("Esto cambió mientras lo veías", "Vuelve atrás y abre la versión actual.")
        }
        Kind::Validation | Kind::Invalid | Kind::Policy | Kind::TooLarge | Kind::MediaType => {
            ("Falta corregir algo", "Vuelve atrás. Lo que escribiste sigue en el formulario.")
        }
        Kind::Internal | Kind::Integrity => (
            "Algo falló en Traza",
            "Intenta de nuevo. Si vuelve a pasar, pide ayuda con este error.",
        ),
    };
    let reference = matches!(error.kind(), Kind::Internal | Kind::Integrity);
    Page::new(title, Section::None)
        .status(StatusCode::from_u16(error.status()).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR))
        .lead(error.message())
        .body(html! {
            div.stack {
                p { (next) }
                @if let Some(field) = error.field() { p.muted { "Campo " code { (field) } } }
                @if reference { p.muted { "Referencia " code { (trace) } } }
                div.row {
                    a.btn.main href="/" { "Ir al inicio" }
                    @if reference { a.btn href=(link_with("/support/nueva", "traza", trace)) { "Pedir ayuda con este error" } }
                    @if error.is("LIVE_DATA_OFF") { a.btn href="/datos" { "Encender consultas en vivo" } }
                    @else if error.kind() == Kind::Unavailable { a.btn href="/support" { "Ver el estado de Traza" } }
                    @if paid { a.btn href="/suscripcion" { "Ver los planes" } }
                }
            }
        })
        .into_response()
}
