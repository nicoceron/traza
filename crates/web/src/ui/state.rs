//! Certainty and progress. A line says how sure a fact is; a point says where work stands.

use maud::{Html, html};

/// How well a fact is supported. Drawn as a map line and always named in words.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Line {
    /// Checked by a person or against a second source.
    Verified,
    /// Follows from an explicit rule.
    Rule,
    /// Deduced. Useful, but not confirmed.
    Inferred,
    /// Exactly as the source wrote it, without interpretation.
    Literal,
    /// A person has to look at it.
    Review,
    /// Left out on purpose.
    Excluded,
    /// The source did not answer or does not have it.
    Missing,
}

impl Line {
    pub const LEGEND: [Self; 6] =
        [Self::Verified, Self::Rule, Self::Inferred, Self::Literal, Self::Review, Self::Excluded];

    pub const fn code(self) -> &'static str {
        match self {
            Self::Verified => "verified",
            Self::Rule => "rule",
            Self::Inferred => "inferred",
            Self::Literal => "literal",
            Self::Review => "review",
            Self::Excluded => "excluded",
            Self::Missing => "missing",
        }
    }

    pub const fn label(self) -> &'static str {
        match self {
            Self::Verified => "Verificado",
            Self::Rule => "Por regla",
            Self::Inferred => "Inferido",
            Self::Literal => "Literal",
            Self::Review => "Por revisar",
            Self::Excluded => "Excluido",
            Self::Missing => "Sin dato",
        }
    }

    pub const fn meaning(self) -> &'static str {
        match self {
            Self::Verified => "Una persona o una segunda fuente lo confirmó.",
            Self::Rule => "Se obtiene con una regla explícita y repetible.",
            Self::Inferred => "Es una deducción útil que nadie ha confirmado.",
            Self::Literal => "Está tal como lo escribió la fuente, sin interpretar.",
            Self::Review => "Falta que una persona lo mire.",
            Self::Excluded => "Se dejó por fuera a propósito.",
            Self::Missing => "La fuente no lo tiene o no respondió.",
        }
    }
}

pub fn line(kind: Line) -> Html {
    line_with(kind, kind.label())
}

pub fn line_with(kind: Line, text: &str) -> Html {
    html! {
        span.line data-line=(kind.code()) title=(kind.meaning()) {
            svg viewBox="0 0 28 12" aria-hidden="true" {
                @match kind {
                    Line::Missing => path d="M1 6h9M18 6h9M12.500 2.500v7M15.500 2.500v7" {},
                    Line::Excluded => path d="M1 6h26" {},
                    _ => path d="M1 6h26" {},
                }
            }
            (text)
        }
    }
}

/// Explains every line used on a page.
pub fn legend(kinds: &[Line]) -> Html {
    html! {
        ul.legend aria-label="Convenciones" {
            @for kind in kinds { li { (line(*kind)) } }
        }
    }
}

/// Where a piece of work stands. Drawn as a map settlement.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mark {
    Open,
    Half,
    Full,
    /// Needs someone now.
    Due,
    Stop,
}

pub fn mark(kind: Mark, text: &str) -> Html {
    let code = match kind {
        Mark::Open => "open",
        Mark::Half => "half",
        Mark::Full => "full",
        Mark::Due => "due",
        Mark::Stop => "stop",
    };
    html! { span.mark data-mark=(code) { (text) } }
}

/// Weight of a message.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Tone {
    Info,
    Good,
    Warn,
    Review,
    Bad,
}

impl Tone {
    pub(super) const fn class(self) -> &'static str {
        match self {
            Self::Info => "note",
            Self::Good => "note good",
            Self::Warn => "note warn",
            Self::Review => "note review",
            Self::Bad => "note bad",
        }
    }
}
