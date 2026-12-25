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
    /// One thing that changed.
    Change {
        what: String,
        before: Option<String>,
        now: String,
        source: Option<(String, String)>,
    },
    Facts(Vec<(String, String)>),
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

    /// One thing that changed: how it was, when there was something before, and how it is now.
    /// `source` is the name and the address of where it was read.
    #[must_use]
    pub fn change(
        self,
        what: impl Into<String>,
        before: Option<String>,
        now: impl Into<String>,
        source: Option<(String, String)>,
    ) -> Self {
        self.with(Part::Change { what: what.into(), before, now: now.into(), source })
    }

    #[must_use]
    pub fn facts(self, rows: impl IntoIterator<Item = (&'static str, String)>) -> Self {
        let rows = rows.into_iter().map(|(name, value)| (name.to_owned(), value)).collect();
        self.with(Part::Facts(rows))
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
