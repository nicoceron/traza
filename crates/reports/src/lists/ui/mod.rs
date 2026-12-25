//! Pages of private lists.

mod data;
mod entries;
mod entry;
mod evidence;
mod import;
mod import_page;
mod index;
mod removal;
mod versions;

use traza_db::{Names, Tx};
use traza_kit::{At, Result, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, ToHtml, html, redirect_with,
    ui::{self, Mark, Section, Tab, Tone},
};

use super::{
    model::{ListStatus, PrivateList},
    store, today,
};

pub use evidence::{panel, show};

pub fn routes() -> Routes {
    Routes::new()
        .merge(index::routes())
        .merge(entries::routes())
        .merge(entry::routes())
        .merge(import::routes())
        .merge(versions::routes())
        .merge(data::routes())
        .merge(removal::routes())
        .form("/cases/{case}/listas-propias", compare)
        .keeps(&[
            "/lists",
            "/lists/{list}",
            "/lists/{list}/casos",
            "/lists/{list}/comprobante",
            "/lists/{list}/datos",
            "/lists/{list}/entradas/{entry}",
            "/lists/{list}/entradas/{entry}/comprobante",
            "/lists/{list}/versiones",
        ])
}

/// Reads a cell of a form that may come empty.
type Short = Str<0, 160>;

/// A list with what every one of its pages needs around its own content.
struct Frame {
    card: PrivateList,
    names: Names,
    /// Its entries were erased.
    purged: bool,
    /// Whoever answers for it still works here.
    owner: bool,
    /// The person who is looking may change it.
    manages: bool,
}

impl Frame {
    fn open(tx: &Tx, list: &str) -> Result<Self> {
        let card = store::get(tx, list, None)?;
        Ok(Self {
            names: tx.names()?,
            purged: store::is_purged(tx, list)?,
            owner: store::owner_available(tx, &card)?,
            manages: tx.can("private_list:manage"),
            card,
        })
    }

    fn href(&self, part: &str) -> String {
        href(&self.card.list_id, part)
    }

    fn expired(&self) -> bool {
        self.card.expired(today())
    }

    /// Whether its time is over, so nobody reads its entries any more.
    fn closed(&self) -> bool {
        self.purged || self.expired()
    }

    /// Whether entries can still change.
    fn open_to_changes(&self) -> bool {
        self.card.status == ListStatus::Active && !self.expired()
    }

    fn tabs(&self) -> [Tab; 4] {
        let tab = |part: &str, label: &str| Tab::new(self.href(part), label);
        [
            tab("", "Entradas").count(if self.purged { 0 } else { self.card.active_entries }),
            tab("versiones", "Versiones"),
            tab("casos", "Casos"),
            tab("datos", "Datos y plazo"),
        ]
    }

    /// The page of one tab.
    fn page(&self, body: impl ToHtml) -> Page {
        Page::new(self.card.metadata.name.to_string(), Section::Lists)
            .crumb("/lists", "Listas propias")
            .lead(self.card.metadata.purpose_code.label())
            .body(html! {
                (ui::tabs("Partes de la lista", &self.tabs()))
                (self.standing())
                (body)
            })
    }

    /// A page inside the list.
    fn inner(&self, title: impl Into<String>) -> Page {
        Page::new(title, Section::Lists)
            .crumb("/lists", "Listas propias")
            .crumb(self.href(""), self.card.metadata.name.to_string())
    }

    /// What keeps the list from being used, and what to do about it.
    fn standing(&self) -> Html {
        let card = &self.card;
        let until = time::date(card.metadata.retain_until);
        let act = |part: &str, what: &str| {
            html! { @if self.manages { " " a href=(self.href(part)) { (what) } "." } }
        };
        if self.purged {
            return ui::notice(
                Tone::Info,
                "El contenido se borró",
                html! { "Quedan sus datos y las versiones, sin entradas." (act("comprobante", "Ver el comprobante")) },
            );
        }
        if card.status == ListStatus::Retired {
            return ui::notice(
                Tone::Info,
                "La lista está retirada",
                html! {
                    "Ya no se compara con ningún caso. "
                    @if self.expired() { "Su plazo terminó el " (until) " y su contenido ya se puede borrar." (act("datos", "Ver cómo borrarlo")) }
                    @else { "Su contenido se puede borrar después del " (until) "." }
                },
            );
        }
        if self.expired() {
            return ui::notice(
                Tone::Warn,
                "Terminó el plazo para conservarla",
                html! { "Se conservaba hasta el " (until) ". Su contenido ya no se muestra ni se compara." (act("datos", "Retírala para poder borrarlo")) },
            );
        }
        if !self.owner {
            return ui::notice(
                Tone::Warn,
                "La lista no tiene quien responda por ella",
                html! { (self.names.of(&card.metadata.owner_id)) " ya no tiene acceso y mientras tanto la lista no se compara." (act("datos", "Elige a otra persona")) },
            );
        }
        if card.overdue(today()) {
            return ui::notice(
                Tone::Warn,
                "Falta confirmar que está al día",
                html! { "La revisión era para el " (time::date(card.review_due_on)) ". Mientras tanto, no encontrar a alguien en ella no cuenta como respuesta." (act("datos", "Confirmar la revisión")) },
            );
        }
        html! {}
    }
}

/// Address of a list, or of something in it.
pub fn href(list: &str, part: &str) -> String {
    let slash = if part.is_empty() || part.starts_with('?') { "" } else { "/" };
    format!("/lists/{list}{slash}{part}")
}

/// Goes back to a page of the list after a change, saying what happened.
fn back(list: &str, part: &str, message: impl Into<String>) -> Response {
    redirect_with(href(list, part), message)
}

/// Where a list stands, as a map symbol and its words.
fn state(card: &PrivateList, purged: bool) -> Html {
    let today = today();
    let (mark, text) = if purged {
        (Mark::Stop, "Contenido borrado")
    } else if card.status == ListStatus::Retired {
        (Mark::Stop, "Retirada")
    } else if card.expired(today) {
        (Mark::Due, "Terminó su plazo")
    } else if card.overdue(today) {
        (Mark::Due, "Falta revisarla")
    } else if card.content_version == 0 {
        (Mark::Open, "Sin entradas")
    } else {
        (Mark::Full, "En uso")
    };
    ui::mark(mark, text)
}

/// When a case last changed, because two of them may have the same title.
fn changed(at: Option<At>) -> Html {
    html! { @if let Some(at) = at { br; span.muted { "Cambió el " (time::moment(at)) } } }
}

fn entries(count: i64) -> String {
    fmt::count(count, "entrada", "entradas")
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Compare {
    revision: i64,
}
unchecked!(Compare);

/// Compares the company of a case with the lists of its policy.
async fn compare(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Compare>,
) -> Out<Response> {
    super::compare(&caller, &case, form.revision, &key).await?;
    Ok(traza_cases::ui::back(&case, "verificaciones", "Comparación hecha"))
}
