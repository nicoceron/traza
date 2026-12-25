//! Long forms that survive leaving the page.
//!
//! A [`Desk`] is the sheet of a case plus what the person left half-written in it. Its long
//! forms keep their text while the person writes, and offer it again when they come back.

use std::ops::Deref;

use serde_json::json;
use traza_db::Tx;
use traza_kit::{At, Result, time};
use traza_web::{
    Body, Caller, Html, Out, Response, Routes, ToHtml,
    axum::response::IntoResponse,
    html, on_paper,
    ui::{self, Autosave, Left, Tone},
};

use super::Sheet;
use crate::{
    Cases,
    drafts::forms::{self, Forgotten, Form, Place, Unfinished, Written},
};

pub(super) fn routes() -> Routes {
    Routes::new().form("/drafts/guardar", keep).form("/drafts/descartar", forget)
}

async fn keep(caller: Caller, Body(written): Body<Written>) -> Out<Response> {
    caller.write(|tx| forms::keep(tx, written))?;
    Ok(().into_response())
}

async fn forget(caller: Caller, Body(asked): Body<Forgotten>) -> Out<Response> {
    caller.write(|tx| forms::forget(tx, &asked))?;
    Ok(().into_response())
}

/// A case someone is working on.
pub struct Desk {
    sheet: Sheet,
    left: Unfinished,
}

impl Deref for Desk {
    type Target = Sheet;
    fn deref(&self) -> &Sheet {
        &self.sheet
    }
}

impl Desk {
    pub fn open(tx: &Tx, case: &str, cases: &Cases) -> Result<Self> {
        let sheet = Sheet::open(tx, case, cases)?;
        let left = Unfinished::of(tx, Place::Case(crate::ident(case)?))?;
        Ok(Self { sheet, left })
    }

    pub fn load(caller: &Caller, case: &str) -> Result<Self> {
        caller.read(|tx| Self::open(tx, case, caller.get::<Cases>()))
    }

    /// Like [`Sheet::form`], but what the person writes is kept until they send it. `title`
    /// names the form in a list, as in `La decisión`. When two forms of a page go to the same
    /// address, `path` tells them apart after a `#`.
    pub fn long_form(&self, path: &str, title: &str, body: impl ToHtml) -> Html {
        let revision = self.work.revision;
        let body = html! { (ui::hidden("revision", revision)) (body) };
        self.left.form(&self.href(path), path, title, Some(revision), body)
    }

    /// What the person left half-written in this case, for forms that do not carry a version.
    pub fn left(&self) -> &Unfinished {
        &self.left
    }
}

/// Element id of a form. Links use it to open the form and fill it again.
fn anchor(name: &str) -> String {
    format!("retomar-{}", name.replace(|c: char| !c.is_ascii_alphanumeric(), "-"))
}

/// Where the form can be taken up again.
pub(super) fn address(name: &str, form: &Form) -> String {
    format!("{}#{}", form.page, anchor(name))
}

impl Unfinished {
    /// Links to every form left half-written here, which may be in other pages.
    pub fn notice(&self) -> Html {
        html! {
            @if !self.forms.is_empty() && !on_paper() {
                (ui::note(Tone::Info, "", html! {
                    "Dejaste algo sin guardar en este caso."
                    ul {
                        @for (name, form) in &self.forms {
                            li { a href=(address(name, form)) { (form.title) } ", " (time::relative(form.kept_at, At::now())) }
                        }
                    }
                }))
            }
        }
    }

    /// A form of this place that keeps what the person writes. `revision` is the version it
    /// changes, to warn when it moved on since the text was written.
    pub fn form(
        &self,
        action: &str,
        name: &str,
        title: &str,
        revision: Option<i64>,
        body: impl ToHtml,
    ) -> Html {
        let left = self.forms.get(name).map(|form| Left {
            says: html! {
                "Escribiste esto " (time::relative(form.kept_at, At::now())) " y no llegaste a guardarlo."
                @if form.revision != revision { " Desde entonces hubo cambios, así que revísalo antes de guardar." }
            },
            fields: form
                .fields
                .iter()
                .map(|field| (field.name.to_string(), field.value.clone()))
                .collect(),
            mark: form.mark.to_string(),
            href: format!("/drafts/{}", self.draft_id),
        });
        let about = json!({"place": self.place, "name": name, "title": title});
        ui::autosave_form(action, &Autosave { id: anchor(name), about, left }, body)
    }
}
