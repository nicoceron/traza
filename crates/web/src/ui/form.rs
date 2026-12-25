//! Fields. Every control has a visible label; optional ones say so.

use maud::{Html, ToHtml, html};

use crate::Req;

/// Destination, hidden idempotency key and fields of a change.
pub fn form(action: &str, body: impl ToHtml) -> Html {
    html! {
        form.fields method="post" action=(action) {
            input type="hidden" name="_key" value=(traza_db::Key::random().as_str());
            (body)
        }
    }
}

/// A search or filter form that refreshes the region `target` while the person types.
pub fn swap_form(action: &str, target: &str, body: impl ToHtml) -> Html {
    html! {
        form method="get" action=(action) data-swap=(target) data-live role="search"
            aria-label="Filtrar esta página" { (body) }
    }
}

pub fn submit(text: &str) -> Html {
    html! { div.row { button.btn.main type="submit" { (text) } } }
}

/// Fields that only matter while the control `name` of the same form has one of `values`.
/// Without the script they are always in view, so their hint says when they count.
pub fn when(name: &str, values: &[&str], body: impl ToHtml) -> Html {
    html! { div.fields data-when=(name) data-is=(values.join("|")) { (body) } }
}

pub fn hidden(name: &str, value: impl std::fmt::Display) -> Html {
    html! { input type="hidden" name=(name) value=(value); }
}

/// A labelled control. Build with the functions of this module and finish by rendering it.
#[derive(Clone)]
pub struct Field {
    name: String,
    label: String,
    kind: Kind,
    value: String,
    hint: Option<String>,
    placeholder: Option<String>,
    required: bool,
    min: Option<usize>,
    sometimes: bool,
    max: Option<usize>,
    pattern: Option<String>,
    min_value: Option<String>,
    max_value: Option<String>,
    autocomplete: Option<&'static str>,
    list: Vec<String>,
    wrong: Option<String>,
}

#[derive(Clone)]
enum Kind {
    Input(&'static str, Option<&'static str>),
    Area,
    Money,
    Select(Vec<Choice>),
    File(String),
}

/// One option of a closed list.
#[derive(Clone)]
pub struct Choice {
    pub value: String,
    pub label: String,
    pub hint: Option<String>,
}

impl Choice {
    pub fn new(value: impl Into<String>, label: impl Into<String>) -> Self {
        Self { value: value.into(), label: label.into(), hint: None }
    }
    #[must_use]
    pub fn hint(mut self, hint: impl Into<String>) -> Self {
        self.hint = Some(hint.into());
        self
    }
}

/// Options from a `choice!` enumeration.
#[macro_export]
macro_rules! options {
    ($name:ty) => {
        <$name>::ALL
            .iter()
            .map(|item| $crate::ui::Choice::new(item.as_str(), item.label()))
            .collect::<Vec<_>>()
    };
}

fn field(name: &str, label: &str, kind: Kind) -> Field {
    Field {
        name: name.into(),
        label: label.into(),
        kind,
        value: String::new(),
        hint: None,
        placeholder: None,
        required: true,
        min: None,
        sometimes: false,
        max: None,
        pattern: None,
        min_value: None,
        max_value: None,
        autocomplete: None,
        list: Vec::new(),
        wrong: None,
    }
}

pub fn text(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("text", None))
}
pub fn search(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("search", Some("search"))).optional()
}
pub fn email(name: &str, label: &str) -> Field {
    let mut field = field(name, label, Kind::Input("email", Some("email")));
    field.autocomplete = Some("email");
    field
}
pub fn tel(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("tel", Some("tel")))
}
pub fn url_field(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("url", Some("url")))
}
pub fn password(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("password", None))
}
pub fn number(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("number", Some("numeric")))
}
/// A number people write with a decimal comma, such as a percentage.
pub fn decimal(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("text", Some("decimal")))
}
pub fn date(name: &str, label: &str) -> Field {
    field(name, label, Kind::Input("date", None))
}
/// Whole pesos.
pub fn money(name: &str, label: &str) -> Field {
    field(name, label, Kind::Money)
}
pub fn textarea(name: &str, label: &str) -> Field {
    field(name, label, Kind::Area)
}
pub fn select(name: &str, label: &str, choices: Vec<Choice>) -> Field {
    field(name, label, Kind::Select(choices))
}
/// `accept` lists extensions or media types.
pub fn file(name: &str, label: &str, accept: &str) -> Field {
    field(name, label, Kind::File(accept.into()))
}

impl Field {
    #[must_use]
    pub fn value(mut self, value: impl std::fmt::Display) -> Self {
        self.value = value.to_string();
        self
    }
    #[must_use]
    pub fn maybe(mut self, value: Option<impl std::fmt::Display>) -> Self {
        self.value = value.map(|value| value.to_string()).unwrap_or_default();
        self
    }
    #[must_use]
    pub fn hint(mut self, hint: impl Into<String>) -> Self {
        self.hint = Some(hint.into());
        self
    }
    #[must_use]
    pub fn placeholder(mut self, text: impl Into<String>) -> Self {
        self.placeholder = Some(text.into());
        self
    }
    #[must_use]
    pub fn optional(mut self) -> Self {
        self.required = false;
        self
    }
    /// Shortest accepted text.
    #[must_use]
    pub fn min(mut self, min: usize) -> Self {
        self.min = Some(min);
        self
    }
    /// Needed only in some cases. The browser never demands it, and the server says when it is
    /// missing.
    #[must_use]
    pub fn sometimes(mut self) -> Self {
        self.required = false;
        self.sometimes = true;
        self
    }
    /// Longest accepted text.
    #[must_use]
    pub fn max(mut self, max: usize) -> Self {
        self.max = Some(max);
        self
    }
    #[must_use]
    pub fn pattern(mut self, pattern: impl Into<String>) -> Self {
        self.pattern = Some(pattern.into());
        self
    }
    /// Accepted range of a number or date.
    #[must_use]
    pub fn between(
        mut self,
        min: Option<impl std::fmt::Display>,
        max: Option<impl std::fmt::Display>,
    ) -> Self {
        self.min_value = min.map(|value| value.to_string());
        self.max_value = max.map(|value| value.to_string());
        self
    }
    /// Suggestions the person may ignore.
    #[must_use]
    pub fn suggest(mut self, values: impl IntoIterator<Item = String>) -> Self {
        self.list = values.into_iter().collect();
        self
    }
    #[must_use]
    pub fn autocomplete(mut self, value: &'static str) -> Self {
        self.autocomplete = Some(value);
        self
    }

    /// What is wrong with the value, for a page that opens with something to fix. It goes away
    /// once the person changes the value.
    #[must_use]
    pub fn wrong(mut self, why: Option<impl Into<String>>) -> Self {
        self.wrong = why.map(Into::into);
        self
    }

    fn control(&self, id: &str, described: Option<&str>) -> Html {
        let hint = described;
        let wrong = self.wrong.as_ref().map(|_| "true");
        html! {
            @match &self.kind {
                Kind::Input(kind, mode) => {
                    input id=(id) name=(self.name) type=(kind) inputmode=[*mode]
                        value=[Some(&self.value).filter(|value| !value.is_empty())]
                        placeholder=[self.placeholder.as_deref()] required[self.required]
                        minlength=[self.min] maxlength=[self.max] pattern=[self.pattern.as_deref()]
                        min=[self.min_value.as_deref()] max=[self.max_value.as_deref()]
                        step=[(*kind == "number").then_some("any")]
                        autocomplete=(self.autocomplete.unwrap_or("off"))
                        list=[(!self.list.is_empty()).then(|| format!("{id}-list"))]
                        aria-describedby=[hint] aria-invalid=[wrong];
                    @if !self.list.is_empty() {
                        datalist id={ (id) "-list" } {
                            @for value in &self.list { option value=(value) {} }
                        }
                    }
                }
                Kind::Money => {
                    div.prefix {
                        span aria-hidden="true" { "COP" }
                        input id=(id) name=(self.name) type="text" inputmode="numeric"
                            value=[Some(&self.value).filter(|value| !value.is_empty())]
                            placeholder=[self.placeholder.as_deref()] required[self.required]
                            pattern="[0-9.,\\s]+" autocomplete="off" aria-describedby=[hint]
                            aria-invalid=[wrong];
                    }
                }
                Kind::Area => {
                    textarea id=(id) name=(self.name) placeholder=[self.placeholder.as_deref()]
                        required[self.required] minlength=[self.min] maxlength=[self.max]
                        aria-describedby=[hint] aria-invalid=[wrong] { (self.value) }
                }
                Kind::Select(choices) => {
                    @let only = self.required && choices.len() == 1;
                    select id=(id) name=(self.name) required[self.required] aria-describedby=[hint]
                        aria-invalid=[wrong] {
                        @if !self.required || self.value.is_empty() && !only {
                            option value="" { (self.placeholder.as_deref().unwrap_or("Elige una opción")) }
                        }
                        @for choice in choices {
                            option value=(choice.value) selected[choice.value == self.value] { (choice.label) }
                        }
                    }
                }
                Kind::File(accept) => {
                    input id=(id) name=(self.name) type="file" accept=(accept) required[self.required]
                        aria-describedby=[hint] aria-invalid=[wrong];
                }
            }
        }
    }
}

impl ToHtml for Field {
    fn append_html_to(&self, out: &mut maud::Output) {
        let id = Req::field_id();
        let hint = self.hint.as_ref().map(|_| format!("{id}-hint"));
        let wrong = self.wrong.as_ref().map(|_| format!("{id}-error"));
        let described: Vec<_> = hint.iter().chain(&wrong).map(String::as_str).collect();
        let described = (!described.is_empty()).then(|| described.join(" "));
        let search = matches!(self.kind, Kind::Input("search", _));
        out.push(html! {
            div.field {
                label for=(id) {
                    (self.label)
                    @if !self.required && !self.sometimes && !search {
                        span.optional { " (opcional)" }
                    }
                }
                @if let Some(text) = &self.hint { span.hint id=[hint.as_deref()] { (text) } }
                (self.control(&id, described.as_deref()))
                @if let Some(text) = &self.wrong { p.error id=[wrong.as_deref()] { (text) } }
            }
        });
    }
}

/// One yes or no.
pub fn check(name: &str, label: &str, on: bool, hint: Option<&str>) -> Html {
    html! {
        label.option {
            input type="checkbox" name=(name) value="true" checked[on];
            span { (label) @if let Some(hint) = hint { span.hint { (hint) } } }
        }
    }
}

/// Choose one, with every option visible.
pub fn radios(name: &str, label: &str, choices: &[Choice], current: &str) -> Html {
    group("radio", name, label, choices, &[current])
}

/// Choose any number.
pub fn multi(name: &str, label: &str, choices: &[Choice], current: &[&str]) -> Html {
    group("checkbox", name, label, choices, current)
}

fn group(kind: &str, name: &str, label: &str, choices: &[Choice], current: &[&str]) -> Html {
    let inline =
        choices.len() <= 5 && choices.iter().all(|c| c.hint.is_none() && c.label.len() < 24);
    html! {
        fieldset {
            legend { (label) }
            div.options.inline[inline] {
                @for choice in choices {
                    label.option {
                        input type=(kind) name=(name) value=(choice.value)
                            checked[current.contains(&choice.value.as_str())]
                            required[kind == "radio"];
                        span {
                            (choice.label)
                            @if let Some(hint) = &choice.hint { span.hint { (hint) } }
                        }
                    }
                }
            }
        }
    }
}

/// Choices from pairs of value and label.
pub fn choices<V: Into<String>, L: Into<String>>(
    pairs: impl IntoIterator<Item = (V, L)>,
) -> Vec<Choice> {
    pairs.into_iter().map(|(value, label)| Choice::new(value, label)).collect()
}
