//! What programs did, for whoever connected them and whoever manages the team.

use serde::Deserialize;
use traza_kit::{At, time, unchecked};
use traza_web::{
    App, Caller, Out, Page, Query, Routes, html,
    ui::{self, Cell, Column, Mark, cell},
};

use super::{agents::HERE as AGENTS, integration_tabs, settings};
use crate::connect::{self, Deeds, Filter, Use};

const HERE: &str = "/integrations/actividad";
/// Requests on each page.
const PAGE: usize = 50;

pub(super) fn routes() -> Routes {
    Routes::new().page(HERE, list)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Looked {
    conexion: Option<String>,
    clave: Option<String>,
    /// `fallos` to see only what was not done.
    ver: Option<String>,
    cursor: Option<String>,
}
unchecked!(Looked);

async fn list(caller: Caller, Query(looked): Query<Looked>) -> Out<Page> {
    let filter = Filter {
        connection: looked.conexion.as_deref(),
        key: looked.clave.as_deref(),
        failed: looked.ver.as_deref() == Some("fallos"),
    };
    let one = filter.connection.is_some() || filter.key.is_some();
    let (uses, names) = caller.read(|tx| {
        Ok((connect::recent(tx, &filter, looked.cursor.as_deref(), PAGE)?, tx.names()?))
    })?;
    let shown = filter.failed.then_some("fallos");
    let nothing = if filter.failed || one || looked.cursor.is_some() {
        "Nada con ese filtro"
    } else {
        "Ningún programa ha usado Traza"
    };
    Ok(settings("Integraciones")
        .lead("Lo que hicieron los asistentes y programas conectados. Se guarda 90 días.")
        .body(html! {
            (integration_tabs())
            section {
                @if one { p { a href=(HERE) { "Ver la actividad de todos los programas" } } }
                (ui::chips("ver", shown, &[(None, "Todo".into()), (Some("fallos"), "Lo que no se hizo".into())]))
                @if uses.items.is_empty() {
                    (ui::empty(nothing, "Cuando un programa consulte o guarde algo, aparece aquí.", ui::btn(AGENTS, "Conectar uno")))
                } @else {
                    (ui::table([Column::new("Cuándo"), Column::new("Programa"), Column::new("Qué hizo"), Column::new("Resultado")])
                        .label("Actividad de los programas")
                        .rows(uses.items.iter().map(|one| row(&caller, one, names.of(&one.person)))))
                    (ui::pager(uses.next_cursor.as_deref()))
                }
            }
        }))
}

fn row(app: &App, one: &Use, who: &str) -> Vec<Cell> {
    let did = app.find::<Deeds>().and_then(|deeds| (deeds.0)(&one.action));
    let (mark, result) = result(one.status);
    vec![
        cell(html! { (time::moment(one.at)) small { (time::relative(one.at, At::now())) } }),
        cell(html! {
            (one.program)
            // A key of the workspace is called like its program and acts for nobody.
            @if who != one.program { small { "Con el nombre de " (who) } }
        }),
        cell(html! { (did.unwrap_or_else(|| one.action.clone())) }),
        cell(ui::mark(mark, result)),
    ]
}

/// What the status of an answer means for whoever reads the page.
const fn result(status: u16) -> (Mark, &'static str) {
    match status {
        ..=399 => (Mark::Full, "Hecho"),
        401 | 403 => (Mark::Stop, "No permitido"),
        404 => (Mark::Open, "No existe"),
        429 => (Mark::Half, "Pidió demasiado"),
        400..=499 => (Mark::Open, "La solicitud tenía un error"),
        500.. => (Mark::Due, "Falló"),
    }
}
