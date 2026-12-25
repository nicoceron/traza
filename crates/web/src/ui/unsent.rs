//! Long forms that survive leaving the page.
//!
//! `traza.js` sends what an [`Autosave`] form says to `/drafts/guardar` while the person writes,
//! and offers it back when they return. A guarded form keeps nothing: the browser asks before
//! leaving it half-written.

use maud::{Html, ToHtml, html};
use serde_json::Value;
use traza_db::Key;

/// How the text of a form is kept until it is sent.
pub struct Autosave {
    /// Element id, so a link can come back to this form and fill it again.
    pub id: String,
    /// What the server needs to know about the form. It comes back with every change.
    pub about: Value,
    /// What the person wrote here before and never sent.
    pub left: Option<Left>,
}

/// A text that was never sent.
pub struct Left {
    /// When it was written and what to look at before using it.
    pub says: Html,
    /// Name and value of each control, in the order of the form.
    pub fields: Vec<(String, String)>,
    /// Identifies this text, so another one is never replaced by mistake.
    pub mark: String,
    /// Where it can be read when it does not fit the form any more.
    pub href: String,
}

/// Like [`super::form`], but its text is kept while the person writes.
pub fn autosave_form(action: &str, keep: &Autosave, body: impl ToHtml) -> Html {
    html! {
        form.fields id=(keep.id) method="post" action=(action) data-autosave=(keep.about) {
            input type="hidden" name="_key" value=(Key::random().as_str());
            @if let Some(left) = &keep.left { (offer(left)) }
            (body)
            p.muted data-saved hidden {}
        }
    }
}

/// Like [`super::form`], but the browser asks before leaving it half-written.
pub fn guarded_form(action: &str, body: impl ToHtml) -> Html {
    html! {
        form.fields method="post" action=(action) data-guard {
            input type="hidden" name="_key" value=(Key::random().as_str());
            (body)
        }
    }
}

fn offer(left: &Left) -> Html {
    let fields = serde_json::json!(left.fields);
    html! {
        div.note role="group" aria-label="Texto sin guardar" data-left=(fields) data-mark=(left.mark) {
            p { (left.says) }
            div.row {
                button.btn.small type="button" data-restore { "Recuperar lo que escribí" }
                button.btn.small.quiet type="button" data-forget { "Descartarlo" }
                a href=(left.href) { "Leerlo aparte" }
            }
        }
    }
}
