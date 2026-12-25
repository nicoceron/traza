//! What changed between two reports of a case, or since one of them.

use serde::Deserialize;
use traza_cases::{Cases, ui::Sheet, work::Revision};
use traza_db::Names;
use traza_kit::{Error, Result, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Choice, cell},
};

use super::{
    changes::{Change, between},
    page, place,
};
use crate::issued::{self, COVERED, Input, Listed, fields};

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases/{case}/informes/comparar", compare)
}

/// Names of the parts that are not the same in the case today as in a report.
pub(super) fn since(
    caller: &Caller,
    input: &Input,
    work: &Revision,
    names: &Names,
) -> Result<Vec<String>> {
    let today = fields::of(&issued::preview(caller.get::<Cases>(), work)?)?;
    let found = between(&fields::of(input)?, &today, names);
    Ok(found.parts.into_iter().map(|part| part.name).collect())
}

/// Stands for the case as it is now, which is not a report yet.
const TODAY: &str = "hoy";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pair {
    antes: Option<String>,
    /// Another report. Without it, the case as it is now.
    despues: Option<String>,
}
unchecked!(Pair);

async fn compare(caller: Caller, Path(case): Path<String>, Query(pair): Query<Pair>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let written = |id: Option<String>| id.filter(|id| !id.is_empty());
    let (sheet, reports, antes, despues, before, after) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let mut reports = issued::list(tx, cases, &case)?;
        reports
            .retain(|report| report.state.template_code != COVERED && report.state.status.done());
        // The report of what the case says now has nothing different to tell.
        let past = reports.iter().find(|report| report.revision < sheet.work.revision);
        let past = past.or(reports.first()).map(|report| report.state.report_id.clone());
        let antes = written(pair.antes).or(past).ok_or_else(|| {
            Error::missing("NOT_FOUND", "Este caso no tiene informes emitidos para comparar.")
        })?;
        let despues = written(pair.despues).filter(|id| id != TODAY);
        let source = |report: &str| issued::source(tx, &caller, &case, report, None);
        let after = match &despues {
            Some(report) => source(report)?.input,
            None => issued::preview(cases, &sheet.work)?,
        };
        let before = source(&antes)?.input;
        Ok((sheet, reports, antes, despues, before, after))
    })?;
    let found = between(&fields::of(&before)?, &fields::of(&after)?, &sheet.names);
    let end = match &despues {
        Some(_) => format!("al de la versión {}", after.revision()),
        None => format!("al caso como está hoy, en la versión {}", after.revision()),
    };
    let lead = format!("Del informe de la versión {} {end}.", before.revision());
    let page = page("Qué cambió", &case, &sheet.work.title).lead(lead);
    Ok(page.body(html! {
        (choose(&reports, &antes, despues.as_deref()))
        @if found.parts.is_empty() {
            (ui::empty("Dicen lo mismo", "Todas las partes tienen el mismo contenido.", ui::btn(&place(&case, &antes, ""), "Volver al informe")))
        }
        @for part in &found.parts {
            section {
                h2 { (part.name) }
                (ui::table(["Qué", "Antes", "Después"]).label(&part.name).rows(part.changes.iter().map(row)))
            }
        }
        @if !found.parts.is_empty() && found.same > 0 {
            p.muted { (same(found.same)) }
        }
    }))
}

fn row(change: &Change) -> Vec<ui::Cell> {
    let side = |told: &Option<Html>, none: &str| {
        cell(told.clone().unwrap_or_else(|| html! { span.muted { (none) } }))
    };
    vec![
        cell(html! { strong { (change.what) } }),
        side(&change.before, "No estaba"),
        side(&change.after, "Ya no está"),
    ]
}

fn same(parts: usize) -> String {
    match parts {
        1 => "La otra parte del informe no cambió.".into(),
        many => format!("Las otras {many} partes del informe no cambiaron."),
    }
}

/// Any two reports of the case, or one of them and the case today.
fn choose(reports: &[Listed], before: &str, after: Option<&str>) -> Html {
    let named = |report: &Listed| {
        let day = time::moment(report.state.created_at);
        Choice::new(&*report.state.report_id, format!("Versión {}, del {day}", report.revision))
    };
    let mut ends = vec![Choice::new(TODAY, "El caso como está hoy")];
    ends.extend(reports.iter().map(named));
    html! {
        form.filters method="get" {
            div.wide { (ui::select("antes", "Antes", reports.iter().map(named).collect()).value(before)) }
            div.wide { (ui::select("despues", "Después", ends).value(after.unwrap_or(TODAY))) }
            (ui::submit("Comparar"))
        }
    }
}
