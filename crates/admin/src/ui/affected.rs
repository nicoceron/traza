//! What a workspace saved with one source, for when that source stops.

use serde::Deserialize;
use traza_kit::{Page as Slice, fmt, unchecked};
use traza_net::Lake;
use traza_source::{
    capability::{self, Serving, State},
    catalog::{self, Binding},
    impact::{self, Affected, Reach, Work},
    runtime::{self, Stock},
};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Item, Section},
};

use super::day;
use crate::status::{DAMAGED, Health};

const MANY: usize = 25;

pub(super) fn routes() -> Routes {
    Routes::new().page("/support/afectado/{capability}", page)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    tipo: Option<Work>,
    cursor: Option<String>,
}
unchecked!(Asked);

async fn page(caller: Caller, Path(id): Path<String>, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require("support:write")?;
    let kind = asked.tipo.unwrap_or(Work::Case);
    let lake = caller.get::<Lake>();
    let (serving, stock, reach, found) = caller.read(|tx| {
        let serving = capability::serving(tx, &id)?;
        let stock = runtime::stock(tx, lake, &id)?;
        let reach = impact::reach(tx, &id)?;
        let found = match &reach {
            Some(_) => Some(impact::resting(tx, &id, kind, asked.cursor.as_deref(), MANY)?),
            None => None,
        };
        Ok((serving, stock, reach, found))
    })?;
    let binding = catalog::find(&id).ok_or_else(|| {
        traza_kit::Error::missing("CAPABILITY_NOT_FOUND", "Esa fuente no existe.")
    })?;
    let mut page = Page::new(binding.label, Section::None).crumb("/support", "Ayuda");
    if caller.can("source:operate") {
        let href = format!("/source-operations/{id}");
        page = page.actions(ui::btn(&href, "Administrar esta fuente"));
    }
    let stopped = stopped(&serving, stock);
    Ok(page.lead(binding.description).body(html! {
        (state(stopped.as_ref()))
        @match (&reach, &found) {
            (Some(reach), Some(found)) => (work(reach, kind, found, stopped.is_some())),
            _ => p { "Tu rol no permite ver los casos, así que aquí no aparece lo que usa esta fuente." },
        }
        (places(binding))
    }))
}

/// How a source that does not answer is doing, and what people read about it.
fn stopped(serving: &Serving, stock: Stock) -> Option<(Html, &str)> {
    if serving.state == State::Active {
        return (stock == Stock::Damaged).then(|| (html! { (Health::Down.label()) }, DAMAGED));
    }
    let title = html! {
        (serving.state.label())
        @if let Some(since) = serving.since { " desde el " (day(since)) }
    };
    let message = serving.customer_message.as_deref();
    Some((title, message.unwrap_or("Está en pausa mientras se revisa.")))
}

fn state(stopped: Option<&(Html, &str)>) -> Html {
    let Some((title, message)) = stopped else {
        return html! { p { "Esta fuente está en servicio. Nada de lo que la usa está detenido." } };
    };
    html! {
        section {
            h2 { (title) }
            p { (message) }
            p {
                "Lo que ya guardaste sigue disponible, tal como se leyó. Las consultas nuevas, los lotes y los seguimientos esperan a que la fuente vuelva."
            }
        }
    }
}

fn work(reach: &Reach, kind: Work, found: &Slice<Affected>, stopped: bool) -> Html {
    let count = |kind| match kind {
        Work::Case => reach.cases,
        Work::Report => reach.reports,
        Work::Watch => reach.watches,
    };
    let chips: Vec<_> = Work::ALL
        .iter()
        .map(|kind| {
            let value = (*kind != Work::Case).then_some(kind.as_str());
            let more = if reach.capped { " o más" } else { "" };
            (value, format!("{} {}{more}", plural(*kind), fmt::int(count(*kind) as i64)))
        })
        .collect();
    let title = if stopped { "Qué está afectado" } else { "Qué la usa" };
    let nothing = match kind {
        Work::Case => "Ningún caso de este espacio de trabajo usa esta fuente.",
        Work::Report => "Ningún informe de este espacio de trabajo usa esta fuente.",
        Work::Watch => "Ningún seguimiento de este espacio de trabajo usa esta fuente.",
    };
    html! {
        section {
            h2 { (title) }
            (ui::chips("tipo", (kind != Work::Case).then_some(kind.as_str()), &chips))
            @if found.items.is_empty() { p { (nothing) } }
            @else {
                (ui::items(found.items.iter().map(|item| {
                    let tab = if kind == Work::Report { "informes" } else { "" };
                    let entry = Item::new(traza_cases::ui::href(&item.case_id, tab), item.title.as_str());
                    match item.case_revision {
                        Some(revision) if kind == Work::Report => entry.meta(html! { "Informe de la versión " (revision) " del caso" }),
                        _ => entry,
                    }
                })))
            }
            (ui::pager(found.next_cursor.as_deref()))
        }
    }
}

const fn plural(kind: Work) -> &'static str {
    match kind {
        Work::Case => "Casos",
        Work::Report => "Informes",
        Work::Watch => "Seguimientos",
    }
}

/// Where people meet this source, whether or not they saved something with it.
fn places(binding: &Binding) -> Html {
    html! {
        section {
            h2 { "Dónde aparece en Traza" }
            ul { @for place in binding.surfaces { li { (place) } } }
        }
    }
}
