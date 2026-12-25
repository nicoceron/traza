//! What a letter says, without how it looks. It is kept this way while it waits.

use serde::{Deserialize, Serialize};

/// A letter. Its subject is also its title.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Letter {
    pub subject: String,
    pub(crate) parts: Vec<Part>,
    /// Why it arrives, at the end.
    pub(crate) reason: Option<String>,
    /// Address that stops letters like this one. Mail programs offer it as a button of their own.
    pub(crate) stop: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Part {
    Text(String),
    Button {
        text: String,
        href: String,
    },
    /// Something with a page of its own, and the title of what follows.
    Heading {
        text: String,
        href: Option<String>,
    },
    Change(Change),
    Facts(Vec<(String, String)>),
}

/// One thing that is different.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Change {
    /// What happened, in a few words.
    pub what: String,
    /// To what it happened, and its address when it has a page.
    pub about: Option<(String, Option<String>)>,
    pub detail: Option<String>,
    pub before: Option<String>,
    pub now: Option<String>,
    /// Name and address of where it was read.
    pub source: Option<(String, String)>,
}

impl Letter {
    pub fn new(subject: impl Into<String>) -> Self {
        // A subject is one line, whatever the names in it carry.
        let subject: String = subject.into();
        let subject = subject.split_whitespace().collect::<Vec<_>>().join(" ");
        Self { subject, parts: Vec::new(), reason: None, stop: None }
    }

    /// The one that tries a mail service out.
    pub fn sample() -> Self {
        Self::new("Traza ya puede enviar correos")
            .text("Este es un correo de prueba. Si lo lees, la configuración funciona.")
            .because("Te escribimos porque alguien que administra Traza pidió esta prueba.")
    }

    fn with(mut self, part: Part) -> Self {
        self.parts.push(part);
        self
    }

    #[must_use]
    pub fn text(self, text: impl Into<String>) -> Self {
        self.with(Part::Text(text.into()))
    }

    #[must_use]
    pub fn button(self, text: impl Into<String>, href: impl Into<String>) -> Self {
        self.with(Part::Button { text: text.into(), href: href.into() })
    }

    #[must_use]
    pub fn heading(self, text: impl Into<String>, href: Option<String>) -> Self {
        self.with(Part::Heading { text: text.into(), href })
    }

    #[must_use]
    pub fn change(self, change: Change) -> Self {
        self.with(Part::Change(change))
    }

    #[must_use]
    pub fn facts(self, rows: impl IntoIterator<Item = (String, String)>) -> Self {
        self.with(Part::Facts(rows.into_iter().collect()))
    }

    /// Why it arrives. Every letter says it.
    #[must_use]
    pub fn because(mut self, reason: impl Into<String>) -> Self {
        self.reason = Some(reason.into());
        self
    }

    /// Address that stops letters like this one.
    #[must_use]
    pub fn stop(mut self, href: impl Into<String>) -> Self {
        self.stop = Some(href.into());
        self
    }
}
