//! Where the data comes from, and what Traza would keep if its owner allowed it.

use std::sync::Arc;

use serde::Deserialize;
use traza_kit::{fmt, unchecked};
use traza_net::Lake;
use traza_web::{
    Caller, Form, Html, Out, Page, Response, Routes, html, redirect_with,
    ui::{self, Column, Section, Tone},
};

use crate::{
    supply::{self, Supplier, Supply},
    tables,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/datos", data).form("/datos", choose)
}

/// Changing where everybody's data comes from belongs to who looks after the installation.
pub(super) const PERMISSION: &str = "source:operate";

async fn data(caller: Caller) -> Out<Page> {
    let supplier = caller.get::<Arc<Supplier>>();
    let now = supplier.now();
    Ok(Page::new("Datos", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(now.meaning())
        .body(html! {
            @if supplier.demo() {
                (ui::note(Tone::Info, "", "Esta es la demostración. Para usar datos reales, cierra Traza y ábrela sin la palabra demo."))
            } @else {
                (choice(now, caller.can(PERMISSION)))
            }
            (copies(caller.get::<Lake>(), now)?)
        }))
}

fn choice(now: Supply, allowed: bool) -> Html {
    if !allowed {
        return ui::note(
            Tone::Info,
            "",
            "Quien administra la instalación elige de dónde salen los datos.",
        );
    }
    let offered = [Supply::Live, Supply::Sample, Supply::Off];
    let choices: Vec<_> = offered
        .into_iter()
        .chain((now == Supply::Full).then_some(Supply::Full))
        .map(|supply| ui::Choice::new(supply.as_str(), supply.label()).hint(supply.meaning()))
        .collect();
    html! {
        section {
            (ui::form("/datos", html! {
                (ui::radios("modo", "De dónde salen los datos", &choices, now.as_str()))
                p.muted {
                    "En vivo, lo que escribas en una búsqueda viaja a la fuente oficial, por ejemplo el NIT de una empresa. Tus casos y tus notas no salen de aquí."
                }
                (ui::submit("Usar estos datos"))
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    modo: Supply,
    /// Chosen on the first page, where the person wants to stay.
    #[serde(default)]
    inicio: bool,
}
unchecked!(Chosen);

async fn choose(caller: Caller, Form(_, form): Form<Chosen>) -> Out<Response> {
    caller.require(PERMISSION)?;
    // A page cannot start complete copies. That takes the command line of the computer.
    if form.modo == Supply::Full && caller.get::<Arc<Supplier>>().now() != Supply::Full {
        return Err(traza_net::Net::locked().into());
    }
    caller.write(|tx| supply::choose(tx, form.modo))?;
    Supplier::apply(&caller.app)?;
    Ok(redirect_with(if form.inicio { "/" } else { "/datos" }, form.modo.label()))
}

fn copies(lake: &Lake, now: Supply) -> traza_kit::Result<Html> {
    let planned = tables::planned()?;
    let (mut rows, mut bytes, mut serves) = (0, 0, "");
    let mut list = ui::table([
        Column::new("Para qué"),
        Column::new("Tabla"),
        Column::num("Filas"),
        Column::num("Tamaño"),
        Column::fit("Se renueva"),
        Column::fit("Copia"),
    ])
    .label("Tablas que Traza guardaría completas");
    for table in &planned {
        rows += table.table.rows;
        bytes += table.plan.bytes;
        let copy = lake.local(&table.table.id)?.filter(|copy| !copy.manifest.sample);
        let first = std::mem::replace(&mut serves, table.group.serves) != table.group.serves;
        list = list.row(vec![
            ui::cell(if first { serves } else { "" }),
            ui::cell(html! { a href=(format!("/sources/{}", table.table.id)) { (table.title) } }),
            ui::num(Some(fmt::int(table.table.rows))),
            ui::num(Some(fmt::bytes(table.plan.bytes))),
            ui::cell(match table.plan.every {
                Some(1) => "cada día",
                Some(..=31) => "cada mes",
                Some(..=100) => "cada tres meses",
                Some(_) => "cada año",
                None => "sin fecha",
            }),
            ui::cell(match (copy, table.group.waits) {
                (Some(copy), _) => traza_kit::time::moment(copy.manifest.started_at),
                (None, Some(_)) => "por revisar".to_owned(),
                (None, None) => "sin copia".to_owned(),
            }),
        ]);
    }
    let waits = tables::GROUPS.iter().find_map(|group| group.waits);
    Ok(html! {
        section {
            h2 { "Copias completas" }
            @if now == Supply::Full {
                p { "Traza está guardando estas tablas, en este orden." }
            } @else {
                p {
                    "Preguntar en vivo alcanza para una empresa o un contrato. Para comparar entidades enteras, Traza necesita "
                    (fmt::int(planned.len() as i64)) " tablas completas, que suman " (fmt::int(rows)) " filas y cerca de " (fmt::bytes(bytes))
                    ". Están cerradas, y ninguna página puede abrirlas."
                }
                p { "Cuando quieras traerlas, escribe " code { "traza datos completos" } " en la terminal de este computador." }
            }
            (list)
            @if let Some(waits) = waits { p.muted { "Por revisar. " (waits) } }
        }
    })
}
