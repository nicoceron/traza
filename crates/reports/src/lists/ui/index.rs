//! Every list of the workspace, and the form for a new one.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Identifier, Result, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, options,
    ui::{self, Choice, Item, Section},
};

use super::{Short, back, state, today};
use crate::lists::{
    commands,
    model::{Basis, CreateList, ListName, ListStatus, Metadata, PrivateList, Purpose, Reason},
    store,
};

pub fn routes() -> Routes {
    Routes::new().page("/lists", index).form("/lists", create).page("/lists/nueva", new)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paged {
    #[serde(default)]
    cursor: Short,
}
unchecked!(Paged);

async fn index(caller: Caller, Query(paged): Query<Paged>) -> Out<Page> {
    let page = Page::new("Listas propias", Section::Lists).lead(
        "Empresas y personas que tu equipo decidió vigilar. Traza las compara con tus contrapartes y te muestra las coincidencias.",
    );
    if !caller.can("private_list:read") {
        caller.require("private_list:screen")?;
        return Ok(page.body(ui::empty(
            "Tu rol no abre las listas",
            "Puedes comparar una contraparte con ellas desde su caso, en Verificaciones. Para ver o cambiar una lista, pide acceso a quien administra el espacio.",
            ui::btn("/cases", "Ver los casos"),
        )));
    }
    let (lists, names, purged) = caller.read(|tx| {
        let lists = store::list(tx, &paged.cursor, 100)?;
        let gone = lists.items.iter().map(|card| store::is_purged(tx, &card.list_id));
        let gone: Vec<bool> = gone.collect::<Result<_>>()?;
        Ok((lists, tx.names()?, gone))
    })?;
    let manages = caller.can("private_list:manage");
    let mut rows: Vec<(PrivateList, bool)> = lists.items.into_iter().zip(purged).collect();
    let order = |(card, _): &(PrivateList, bool)| {
        (card.status == ListStatus::Retired, traza_kit::text::fold(&card.metadata.name))
    };
    rows.sort_by_key(order);
    let new = html! { @if manages { (ui::main_btn("/lists/nueva", "Crear una lista")) } };
    Ok(page.actions(html! { @if !rows.is_empty() { (new) } }).body(html! {
        @if rows.is_empty() {
            (ui::empty(
                "Todavía no hay listas",
                "Crea una con las empresas que quieres tener presentes, por ejemplo proveedores excluidos o conflictos de interés declarados. Puedes traerlas de Excel.",
                new,
            ))
        } @else {
            h2.sr { (fmt::count(rows.len() as i64, "lista", "listas")) }
            (ui::items(rows.iter().map(|(card, purged)| {
                let item = Item::new(super::href(&card.list_id, ""), card.metadata.name.to_string())
                    .body(card.metadata.purpose_code.label())
                    .meta(state(card, *purged))
                    .meta(super::entries(if *purged { 0 } else { card.active_entries }));
                let item = if card.status == ListStatus::Active {
                    item.meta(format!("Revisión para el {}", time::date(card.review_due_on)))
                } else {
                    item
                };
                item.meta(names.of(&card.metadata.owner_id))
            })))
            (ui::pager(lists.next_cursor.as_deref()))
        }
    }))
}

/// How often a list is reviewed. `current` keeps a cadence set some other way.
pub(super) fn cadences(current: Option<i64>) -> Vec<Choice> {
    let mut choices = ui::choices([
        ("30", "Cada mes"),
        ("90", "Cada tres meses"),
        ("180", "Cada seis meses"),
        ("365", "Cada año"),
    ]);
    if let Some(days) = current
        && choices.iter().all(|choice| choice.value != days.to_string())
    {
        let label = format!("Cada {}", fmt::count(days, "día", "días"));
        choices.push(Choice::new(days.to_string(), label));
    }
    choices
}

/// The fields about the list itself, for a new one or to change them.
pub(super) fn fields(metadata: Option<&Metadata>, people: Vec<Choice>, me: &str) -> Html {
    let today = today();
    let last = today.checked_add_months(chrono::Months::new(120)).unwrap_or(today);
    html! {
        (ui::text("name", "Nombre").maybe(metadata.map(|m| &m.name)).max(120).placeholder("Proveedores excluidos"))
        @if metadata.is_none() {
            (ui::radios("purpose_code", "Para qué se usa", &options!(Purpose), ""))
        }
        (ui::textarea("legal_basis", "Por qué puedes tener estos datos").maybe(metadata.map(|m| &m.legal_basis)).max(1000)
            .hint("Por ejemplo, un contrato, una obligación legal o la autorización de las personas."))
        div.cols {
            (ui::select("owner_id", "Quién responde por ella", people).value(metadata.map_or(me, |m| &m.owner_id)))
            (ui::select("review_cadence_days", "Cada cuánto se revisa", cadences(metadata.map(|m| m.review_cadence_days)))
                .value(metadata.map_or(90, |m| m.review_cadence_days)))
            (ui::date("retain_until", "Hasta cuándo se conserva").maybe(metadata.map(|m| m.retain_until)).between(Some(today), Some(last))
                .hint("Después de ese día deja de compararse y su contenido no se muestra."))
        }
    }
}

async fn new(caller: Caller) -> Out<Page> {
    caller.require("private_list:manage")?;
    let people = caller.read(super::data::people)?;
    Ok(Page::new("Crear una lista", Section::Lists)
        .crumb("/lists", "Listas propias")
        .lead("Primero sus datos. Después agregas las empresas a mano o desde Excel.")
        .body(html! { div.narrow {
            (ui::form("/lists", html! {
                (fields(None, people, &caller.viewer.principal))
                p.muted { "El uso no se puede cambiar después. Si necesitas otro uso, crea otra lista." }
                (ui::submit("Crear la lista"))
            }))
        } }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewList {
    name: ListName,
    purpose_code: Purpose,
    legal_basis: Basis,
    owner_id: Identifier,
    review_cadence_days: i64,
    retain_until: NaiveDate,
}
unchecked!(NewList);

async fn create(caller: Caller, Form(key, form): Form<NewList>) -> Out<Response> {
    let body = CreateList {
        metadata: Metadata {
            name: form.name,
            purpose_code: form.purpose_code,
            legal_basis: form.legal_basis,
            owner_id: form.owner_id,
            review_cadence_days: form.review_cadence_days,
            retain_until: form.retain_until,
        },
        reason: Reason::new(form.purpose_code.label()).map_err(traza_kit::Error::internal)?,
    };
    let done = caller.write(|tx| commands::create(tx, &body, &key))?;
    Ok(back(&done.list.list_id, "", "Lista creada"))
}
