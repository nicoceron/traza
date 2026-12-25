use maud::{Html, ToHtml, html};
use traza_kit::{At, time};

use super::state::Tone;
use crate::{Req, on_paper};

/// Link that looks like a button.
pub fn btn(href: &str, text: &str) -> Html {
    html! { a.btn href=(href) { (text) } }
}

/// The one action a page is about.
pub fn main_btn(href: &str, text: &str) -> Html {
    html! { a.btn.main href=(href) { (text) } }
}

pub fn small_btn(href: &str, text: &str) -> Html {
    html! { a.btn.small href=(href) { (text) } }
}

pub fn link_btn(href: &str, text: &str) -> Html {
    html! { a.btn.quiet href=(href) { (text) } }
}

pub fn copy(value: &str, text: &str) -> Html {
    html! { button.btn.small type="button" data-copy=(value) { (text) } }
}

/// The way to a page. In the copy of a workspace it starts at its cover and goes only through
/// the pages that the copy has.
pub fn crumbs<'a>(way: impl IntoIterator<Item = (&'a str, &'a str)>) -> Html {
    let paper = Req::current().filter(|req| req.paper);
    let has = |href: &str| {
        let path = href.split(['?', '#']).next().unwrap_or(href);
        paper.as_ref().is_none_or(|req| req.app.keeps(path).is_some())
    };
    let cover = paper.as_ref().filter(|req| req.path != "/").map(|_| ("/", "Contenido"));
    let way = way.into_iter().filter(|(href, _)| has(href));
    let way: Vec<_> = cover.into_iter().chain(way).collect();
    html! {
        @if !way.is_empty() {
            nav.crumbs aria-label="Ruta" { @for (href, label) in way { a href=(href) { (label) } } }
        }
    }
}

/// A message that stays on the page.
pub fn note(tone: Tone, title: &str, body: impl ToHtml) -> Html {
    html! {
        div class=(tone.class()) role=[(tone == Tone::Bad).then_some("alert")] {
            @if !title.is_empty() { h3 { (title) } }
            div { (body) }
        }
    }
}

/// The same, before any other heading of the page: its title is one of the second level.
pub fn notice(tone: Tone, title: &str, body: impl ToHtml) -> Html {
    html! {
        div class=(tone.class()) role=[(tone == Tone::Bad).then_some("alert")] {
            h2 { (title) }
            div { (body) }
        }
    }
}

/// What to do when there is nothing yet. A copy only says that there was nothing.
pub fn empty(title: &str, body: impl ToHtml, actions: impl ToHtml) -> Html {
    if on_paper() {
        return html! { p { (title) "." } };
    }
    let actions = actions.to_html().into_string();
    html! {
        div.empty {
            h2 { (title) }
            p { (body) }
            @if !actions.is_empty() { div.row { (Html::from_already_escaped(actions)) } }
        }
    }
}

pub struct Tab {
    pub href: String,
    pub label: String,
    pub count: Option<i64>,
}

impl Tab {
    pub fn new(href: impl Into<String>, label: impl Into<String>) -> Self {
        Self { href: href.into(), label: label.into(), count: None }
    }

    #[must_use]
    pub fn count(mut self, count: i64) -> Self {
        self.count = (count > 0).then_some(count);
        self
    }
}

/// Parts of one record. The current one is found by address.
pub fn tabs(label: &str, tabs: &[Tab]) -> Html {
    let req = Req::current();
    let here = req.as_ref().map(|req| req.here()).unwrap_or_default();
    // A copy only has the pages that go in it.
    let paper = req.as_ref().filter(|req| req.paper);
    let has = |tab: &&Tab| {
        let path = tab.href.split('?').next().unwrap_or_default();
        paper.is_none_or(|req| req.app.keeps(path).is_some())
    };
    let tabs: Vec<&Tab> = tabs.iter().filter(has).collect();
    // The longest matching address wins, so `/casos/1` stays quiet on `/casos/1/tareas`.
    let current = tabs
        .iter()
        .enumerate()
        .filter(|(_, tab)| here == tab.href || here.split('?').next() == Some(tab.href.as_str()))
        .max_by_key(|(_, tab)| (here == tab.href, tab.href.len()))
        .map(|(index, _)| index);
    html! {
        nav.tabs aria-label=(label) {
            @for (index, tab) in tabs.iter().enumerate() {
                a href=(tab.href) aria-current=[(current == Some(index)).then_some("page")] {
                    (tab.label)
                    @if let Some(count) = tab.count { span.n { (traza_kit::fmt::int(count)) } }
                }
            }
        }
    }
}

/// Quick filters that are links. `options` holds value, label and optional count.
pub fn chips(name: &str, current: Option<&str>, options: &[(Option<&str>, String)]) -> Html {
    let Some(req) = Req::current() else { return html! {} };
    html! {
        ul.chips {
            @for (value, label) in options {
                li {
                    a.chip href=(req.with_param(name, *value))
                        aria-current=[(*value == current).then_some("true")] { (label) }
                }
            }
        }
    }
}

/// The same text with amounts and percentages that never part from their sign at the end of a
/// line.
pub(super) fn joined(text: impl ToHtml) -> Html {
    let text = text.to_html().into_string();
    Html::from_already_escaped(text.replace("$ ", "$\u{a0}").replace(" %", "\u{a0}%"))
}

/// One entry of a list of records.
pub struct Item {
    pub href: String,
    pub title: String,
    pub body: Option<Html>,
    pub meta: Vec<Html>,
    pub aside: Option<Html>,
}

impl Item {
    pub fn new(href: impl Into<String>, title: impl Into<String>) -> Self {
        Self { href: href.into(), title: title.into(), body: None, meta: Vec::new(), aside: None }
    }
    #[must_use]
    pub fn body(mut self, body: impl ToHtml) -> Self {
        self.body = Some(joined(body));
        self
    }
    #[must_use]
    pub fn meta(mut self, meta: impl ToHtml) -> Self {
        self.meta.push(joined(meta));
        self
    }
    #[must_use]
    pub fn aside(mut self, aside: impl ToHtml) -> Self {
        self.aside = Some(aside.to_html());
        self
    }
}

pub fn items(items: impl IntoIterator<Item = Item>) -> Html {
    html! {
        ul.items {
            @for item in items {
                @let away = item.href.starts_with("https://");
                li {
                    div {
                        h3 {
                            a href=(item.href) target=[away.then_some("_blank")]
                                rel=[away.then_some("noreferrer")] { (item.title) }
                        }
                        @if let Some(body) = item.body { p { (body) } }
                        @if !item.meta.is_empty() {
                            div.meta { @for meta in item.meta { span { (meta) } } }
                        }
                    }
                    @if let Some(aside) = item.aside { div.aside { (aside) } }
                }
            }
        }
    }
}

/// Folded detail for people who want it.
pub fn more(title: &str, body: impl ToHtml) -> Html {
    html! { details.more { summary { (title) } div { (body) } } }
}

/// A native dialog. Open it with [`button_dialog`].
pub fn dialog(id: &str, title: &str, body: impl ToHtml) -> Html {
    let heading = format!("{id}-title");
    html! {
        dialog id=(id) aria-labelledby=(heading) {
            header {
                h2 id=(heading) { (title) }
                button.close type="button" commandfor=(id) command="close" aria-label="Cerrar" {
                    svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor"
                        stroke-width="2" aria-hidden="true" { path d="m1 1 12 12M13 1 1 13" {} }
                }
            }
            (body)
        }
    }
}

/// `class` accepts `main`, `small`, `quiet` and `danger`.
pub fn button_dialog(id: &str, text: &str, class: &str) -> Html {
    html! {
        button class={ "btn " (class) } type="button" commandfor=(id) command="show-modal" { (text) }
    }
}

pub fn menu(label: &str, body: impl ToHtml) -> Html {
    html! { details.menu { summary.btn.small { (label) } div { (body) } } }
}

/// Real stages of a process. `current` is the stage in progress.
pub fn steps(stages: &[&str], current: usize) -> Html {
    html! {
        ol.steps {
            @for (index, stage) in stages.iter().enumerate() {
                li data-done[index < current] aria-current=[(index == current).then_some("step")] {
                    (stage)
                }
            }
        }
    }
}

/// What happened, newest first. Each entry has a moment, a sentence and optional detail.
pub fn history(entries: &[(At, Html, Option<Html>)]) -> Html {
    html! {
        ol.history {
            @for (at, title, detail) in entries {
                li {
                    div { (title) }
                    time datetime=(at) { (time::moment(*at)) }
                    @if let Some(detail) = detail { div.muted { (detail) } }
                }
            }
        }
    }
}

/// Values with a proportional bar: name, link, share of the longest (0 to 100) and value.
pub fn figure_list(rows: &[(String, Option<String>, f64, String)]) -> Html {
    html! {
        div.rows {
            @for (name, href, share, value) in rows {
                @let inside = html! {
                    span.name { (name) }
                    span.track { i style=(format!("--v:{share:.2}")) {} }
                    span.num { (value) }
                };
                @if let Some(href) = href { a href=(href) { (inside) } } @else { div { (inside) } }
            }
        }
    }
}
