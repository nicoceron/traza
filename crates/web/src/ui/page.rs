//! A page: its heading, its body, where it comes from and what search engines read about it.

use axum::response::{IntoResponse, Response};
use http::StatusCode;
use maud::{DOCTYPE, Html, ToHtml, html};
use traza_kit::{At, time};

use super::{
    parts::{crumbs, joined},
    shell,
};
use crate::{Req, Welcome, assets};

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

/// A source a page relies on, shown in its margin with its cut-off.
#[derive(Debug, Clone)]
pub struct Origin {
    pub name: String,
    pub href: Option<String>,
    pub at: Option<At>,
    pub note: Option<String>,
    invented: bool,
}

impl Origin {
    pub fn new(name: impl Into<String>) -> Self {
        Self { name: name.into(), href: None, at: None, note: None, invented: false }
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
    /// Its rows are examples that Traza brings, so nothing that comes from them is true.
    #[must_use]
    pub fn invented(mut self) -> Self {
        self.invented = true;
        self.note("Datos de ejemplo, inventados")
    }

    fn line(&self) -> Html {
        html! {
            @match &self.href {
                Some(href) if href.starts_with('/') => a href=(href) { (self.name) },
                Some(href) => a href=(href) rel="noopener noreferrer" target="_blank" { (self.name) },
                None => (self.name),
            }
            @if let Some(at) = self.at { ", leída el " (time::moment(at)) }
            @if let Some(note) = &self.note { ". " (note) }
        }
    }
}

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
    canonical: Option<String>,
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
            canonical: None,
        }
    }

    /// One sentence that says what this page is for or what it found.
    #[must_use]
    pub fn lead(mut self, lead: impl ToHtml) -> Self {
        self.lead = Some(joined(lead));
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
    /// The one address where search engines keep this page. They keep no page without it.
    #[must_use]
    pub fn canonical(mut self, path: impl Into<String>) -> Self {
        self.canonical = Some(path.into());
        self
    }

    fn head(&self) -> Html {
        html! {
            div.head {
                (crumbs(self.crumbs.iter().map(|(href, label)| (href.as_str(), label.as_str()))))
                h1 tabindex="-1" { (self.title) }
                @if let Some(lead) = &self.lead { p.lead { (lead) } }
                @if let Some(actions) = &self.actions { div.row.actions { (actions) } }
            }
        }
    }

    /// Provenance in the sheet margin, as on a printed map.
    fn margin(&self, req: Option<&Req>) -> Html {
        html! { footer.margin { (self.sources()) (shell::foot(req)) } }
    }

    fn sources(&self) -> Html {
        html! {
            @if !self.origins.is_empty() {
                div {
                    strong { "Fuentes de esta página" }
                    ul { @for origin in &self.origins { li { (origin.line()) } } }
                }
            }
        }
    }

    /// What search engines and link previews read. A page without an address of its own is never
    /// kept by anybody, and neither is one with made-up data.
    fn known(&self, req: &Req, welcome: &Welcome) -> Html {
        let own = self.canonical.as_ref().map(|path| req.app.cfg.link(path));
        html! {
            @if own.is_none() || !welcome.real(&req.app) {
                meta name="robots" content="noindex, follow";
            }
            @if let Some(own) = own {
                link rel="canonical" href=(own);
                meta property="og:type" content="website";
                meta property="og:site_name" content="Traza";
                meta property="og:locale" content="es_CO";
                meta property="og:title" content=(self.title);
                @if let Some(text) = &self.description { meta property="og:description" content=(text); }
                meta property="og:url" content=(own);
                meta property="og:image" content=(req.app.cfg.link(&assets::url("compartir.png")));
                meta property="og:image:width" content="1200";
                meta property="og:image:height" content="630";
                meta name="twitter:card" content="summary_large_image";
            }
        }
    }

    fn content(&self, req: Option<&Req>, warning: Html) -> Html {
        html! {
            main id="contenido" {
                (warning)
                @if self.heading { (self.head()) }
                (self.body)
            }
            (self.margin(req))
        }
    }

    /// The page inside the parts of Traza for whoever has come in, inside its public side for a
    /// visitor, or alone.
    fn framed(&self, req: Option<&Req>) -> Html {
        let viewer = req.and_then(|req| Some((req, req.viewer.as_ref()?)));
        let welcome = req.and_then(|req| Some((req, req.app.welcome()?)));
        if self.plain || viewer.is_none() && welcome.is_none() {
            let header = html! { header.bar { (shell::brand()) } };
            return html! { div.plain { (header) (self.content(req, html! {})) } };
        }
        if let Some((req, viewer)) = viewer {
            let paying = req.path.starts_with("/suscripcion");
            let warning = if paying {
                html! {}
            } else {
                shell::warning(viewer)
            };
            return html! {
                div.shell {
                    (shell::bar(req, viewer))
                    (shell::rail(self.section, viewer))
                    div.sheet {
                        div.ruler aria-hidden="true" {}
                        (self.content(Some(req), warning))
                    }
                }
            };
        }
        let front = welcome.map(|(req, welcome)| shell::front(req, welcome));
        let invented = self.origins.iter().any(|origin| origin.invented);
        let warning = if invented {
            shell::made_up()
        } else {
            html! {}
        };
        html! { div.plain { @if let Some(front) = front { (front) } (self.content(req, warning)) } }
    }

    /// The page kept apart from Traza: what it says, where it comes from and when it was saved.
    fn paper(&self) -> Html {
        html! {
            (DOCTYPE)
            html lang="es-CO" {
                head {
                    meta charset="utf-8";
                    meta name="viewport" content="width=device-width, initial-scale=1";
                    meta name="robots" content="noindex";
                    title { (self.title) }
                    (self.looks())
                }
                body {
                    div.plain {
                        header.bar { (shell::brand()) }
                        main { @if self.heading { (self.head()) } (self.body) }
                        footer.margin {
                            (self.sources())
                            p { "Copia guardada el " (time::moment(At::now())) }
                        }
                    }
                }
            }
        }
    }

    fn looks(&self) -> Html {
        html! {
            link rel="stylesheet" href=(assets::url("traza.css"));
            @for style in &self.styles { link rel="stylesheet" href=(assets::url(style)); }
        }
    }

    fn render_with(&self, req: Option<&Req>) -> Html {
        if req.is_some_and(|req| req.paper) {
            return self.paper();
        }
        let flash = req.and_then(|req| req.flash.as_ref());
        let public = req.filter(|req| req.viewer.is_none());
        let public = public.and_then(|req| Some((req, req.app.welcome()?)));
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
                    @if let Some((req, welcome)) = public { (self.known(req, welcome)) }
                    meta name="theme-color" content="#14342b";
                    link rel="icon" href="/icono.svg" type="image/svg+xml";
                    link rel="manifest" href="/site.webmanifest";
                    link rel="preload" href=(assets::url("archivo.woff2")) as="font" type="font/woff2" crossorigin;
                    (self.looks())
                    script type="module" src=(assets::url("traza.js")) {}
                    @for script in &self.scripts { script type="module" src=(assets::url(script)) {} }
                }
                body {
                    a.skip href="#contenido" { "Saltar al contenido" }
                    (self.framed(req))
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

impl Page {
    pub(crate) fn drawn(&self) -> String {
        self.render_with(Req::current().as_deref()).into_string()
    }
}

impl IntoResponse for Page {
    fn into_response(self) -> Response {
        let req = Req::current();
        (self.status, self.render_with(req.as_deref())).into_response()
    }
}
