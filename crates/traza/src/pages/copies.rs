//! The complete copies: which tables they are, where each one is and how to delete them.

use std::sync::Arc;

use traza_kit::{At, Error, Result, fmt, time};
use traza_net::{Lake, lake::LocalTable};
use traza_web::{
    Caller, Html, Out, Response, Routes, html, redirect_with,
    ui::{self, Column, Tone},
};

use super::data::PERMISSION;
use crate::{
    bring::{self, Bringer, Stage},
    supply::{Supplier, Supply},
    tables::{self, GROUPS, Planned},
};

pub(super) fn routes() -> Routes {
    Routes::new().form("/datos/borrar", delete)
}

/// A table of the list with what there is of it here.
struct Shown {
    table: Planned,
    copy: Option<Arc<LocalTable>>,
    /// What the copy takes in the disk.
    size: Option<u64>,
    /// Whether the owner asked for it.
    wanted: bool,
    stage: Option<Stage>,
}

fn shown(caller: &Caller, now: Supply) -> Result<Vec<Shown>> {
    let (lake, bringer) = (caller.get::<Lake>(), caller.get::<Arc<Bringer>>());
    let wanted = if now == Supply::Full { bring::wanted(&caller.app.db)? } else { Vec::new() };
    let all = tables::planned()?.into_iter().map(|table| {
        // A damaged copy counts as none.
        let copy = lake.local(table.id()).ok().flatten().filter(|copy| !copy.manifest.sample);
        Shown {
            size: copy.as_ref().and_then(|_| lake.size(table.id())),
            copy,
            wanted: wanted.iter().any(|other| other.id() == table.id()),
            stage: bringer.stage(table.id()),
            table,
        }
    });
    Ok(all.collect())
}

pub(super) fn section(caller: &Caller, now: Supply) -> Result<Html> {
    let tables = shown(caller, now)?;
    let kept: u64 = tables.iter().filter_map(|shown| shown.size).sum();
    let open = now == Supply::Full;
    Ok(html! {
        section id="copias" data-poll="5000" {
            h2 { "Copias completas" }
            @if open { (progress(&tables)) } @else { (closed(&tables)) }
            (failures(&tables))
            (list(&tables))
            @if let Some(waits) = GROUPS.iter().find_map(|group| group.waits) {
                p.muted { "Por revisar. " (waits) }
            }
            @if !open && kept > 0 { (keeping(kept, caller.can(PERMISSION))) }
        }
    })
}

/// The tables that did not arrive, with the reason of each one.
fn failures(tables: &[Shown]) -> Html {
    let failed: Vec<_> = tables
        .iter()
        .filter_map(|shown| match &shown.stage {
            Some(Stage::Failed { why, again, .. }) => Some((shown.table.title, why, again)),
            _ => None,
        })
        .collect();
    let title = fmt::count(failed.len() as i64, "tabla no llegó", "tablas no llegaron");
    html! {
        @if !failed.is_empty() {
            (ui::note(Tone::Warn, &title, html! {
                @for (title, why, again) in failed {
                    p { strong { (title) } ". " (why) " Traza lo intenta de nuevo el " (time::moment(*again)) "." }
                }
            }))
        }
    }
}

/// What is happening while the copies are open.
fn progress(tables: &[Shown]) -> Html {
    let wanted = tables.iter().filter(|shown| shown.wanted).count();
    let ready = tables.iter().filter(|shown| shown.wanted && shown.copy.is_some()).count();
    html! {
        p {
            @if ready == wanted {
                "Las " (fmt::int(wanted as i64)) " tablas que pediste están completas. Cada pocas horas Traza pregunta qué cambió y trae solo eso."
            } @else {
                "Traza trae las tablas una por una. Van " (fmt::int(ready as i64)) " de " (fmt::int(wanted as i64)) ". Puedes seguir trabajando. Si cierras Traza, la próxima vez continúa donde iba."
            }
        }
        p { "Para detenerlas, escribe " code { "traza datos vivo" } " en la terminal de este computador." }
    }
}

/// Why anyone would open them, and how.
fn closed(tables: &[Shown]) -> Html {
    let rows = tables.iter().map(|shown| shown.table.table.rows).sum::<i64>();
    let bytes = tables.iter().map(|shown| shown.table.plan.bytes).sum();
    html! {
        p {
            "Preguntar en vivo alcanza para una empresa o un contrato. Para comparar entidades enteras, Traza necesita "
            (fmt::int(tables.len() as i64)) " tablas completas, que suman " (fmt::int(rows)) " filas y cerca de " (fmt::bytes(bytes))
            ". Están cerradas, y ninguna página puede abrirlas."
        }
        p { "Cuando quieras traerlas, escribe " code { "traza datos completos" } " en la terminal de este computador." }
    }
}

fn list(tables: &[Shown]) -> Html {
    let mut serves = "";
    let columns = [
        Column::new("Para qué"),
        Column::new("Tabla"),
        Column::num("Filas"),
        Column::num("Tamaño"),
        Column::fit("Se renueva"),
        Column::fit("Copia"),
    ];
    let mut list = ui::table(columns).label("Tablas que Traza guardaría completas");
    for shown in tables {
        let (table, group) = (&shown.table, shown.table.group);
        let first = std::mem::replace(&mut serves, group.serves) != group.serves;
        let rows = shown.copy.as_ref().map(|copy| copy.manifest.rows as i64);
        list = list.row(vec![
            ui::cell(if first { serves } else { "" }),
            ui::cell(html! { a href=(format!("/sources/{}", table.id())) { (table.title) } }),
            ui::num(Some(fmt::int(rows.unwrap_or(table.table.rows)))),
            ui::num(Some(fmt::bytes(shown.size.unwrap_or(table.plan.bytes)))),
            ui::cell(match table.plan.every {
                Some(1) => "cada día",
                Some(..=31) => "cada mes",
                Some(..=100) => "cada tres meses",
                Some(_) => "cada año",
                None => "sin fecha",
            }),
            ui::cell(state(shown)),
        ]);
    }
    html! { (list) }
}

/// Where a table is, in a few words.
fn state(shown: &Shown) -> String {
    let copy = shown.copy.as_ref().map(|copy| copy.manifest.finished_at);
    match (&shown.stage, copy) {
        (Some(Stage::Coming { .. }), Some(_)) => "buscando cambios".into(),
        (Some(Stage::Coming { rows: 0 }), None) => "empezando".into(),
        (Some(Stage::Coming { rows }), None) => format!("van {} filas", fmt::int(*rows as i64)),
        (Some(Stage::Kept { checked }), _) => {
            format!("revisada {}", time::relative(*checked, At::now()))
        }
        (_, Some(at)) => at
            .map_or_else(|| "completa".into(), |at| format!("del {}", time::date(at.local_date()))),
        (Some(Stage::Failed { .. }), None) => "no llegó".into(),
        (_, None) if shown.table.group.waits.is_some() => "por revisar".into(),
        (_, None) if shown.wanted => "en espera".into(),
        (_, None) => "sin copia".into(),
    }
}

/// Copies that stay after closing them. They answer, and nobody renews them.
fn keeping(bytes: u64, allowed: bool) -> Html {
    html! {
        p { "Las copias que ya tienes ocupan " (fmt::bytes(bytes)) ". Traza las sigue usando y ya no las renueva." }
        @if allowed {
            (ui::button_dialog("borrar-copias", "Borrar las copias", "danger"))
            (ui::dialog("borrar-copias", "Borrar las copias completas", ui::form("/datos/borrar", html! {
                p { "Se liberan " (fmt::bytes(bytes)) " en el disco. Tus casos, listas y documentos se quedan." }
                p { "Si después las quieres de vuelta, hay que traerlas otra vez completas." }
                button.btn.danger type="submit" { "Borrar las copias" }
            })))
        }
    }
}

async fn delete(caller: Caller) -> Out<Response> {
    caller.require(PERMISSION)?;
    if caller.get::<Arc<Supplier>>().now() == Supply::Full {
        return Err(Error::conflict(
            "COPIES_OPEN",
            "Primero detén las copias. Mientras estén abiertas, Traza las traería otra vez.",
        )
        .into());
    }
    let lake = caller.get::<Lake>();
    for table in tables::planned()? {
        // A version that a person accepted is evidence of a decision, not a copy to spare.
        if lake.accepted(table.id())?.is_none() {
            if !matches!(lake.local(table.id()), Ok(Some(copy)) if copy.manifest.sample) {
                lake.drop_table(table.id())?;
            }
            lake.sweep(table.id())?;
        }
    }
    Ok(redirect_with("/datos", "Copias borradas"))
}
