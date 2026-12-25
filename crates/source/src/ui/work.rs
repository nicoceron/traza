//! What people have saved with the data of a source.

use traza_kit::{fmt, text::together};
use traza_web::{Html, html};

use crate::{
    impact::Work,
    operations::{Impact, WorkCounts},
};

/// What the workspace of the person has saved with data of this source.
pub(super) fn list(impact: &Impact) -> Html {
    let counts = &impact.work;
    let total = [counts.tenant_cases, counts.tenant_reports, counts.tenant_watches];
    let total: usize = total.into_iter().flatten().sum();
    let named = impact.tenant_sample.len();
    html! {
        p { (count(counts, 1)) }
        @if named > 0 {
            ul {
                @for item in &impact.tenant_sample {
                    li {
                        a href=(traza_cases::ui::href(&item.case_id, tab(item.kind))) { (item.title) }
                        @if item.kind != Work::Case { ", " (item.kind.label().to_lowercase()) }
                    }
                }
            }
        }
        @if total > named { p { a href={ "/support/afectado/" (impact.capability_id) } { "Ver todo lo que la usa" } } }
    }
}

/// `3 casos y 1 informe de este espacio de trabajo usan sus datos.`
///
/// Work that rests on several of the `sources` was counted once for each.
pub(super) fn count(counts: &WorkCounts, sources: usize) -> String {
    let (Some(cases), Some(reports), Some(watches)) =
        (counts.tenant_cases, counts.tenant_reports, counts.tenant_watches)
    else {
        return "Tu rol no permite ver los casos, así que aquí no se cuentan los que la usan."
            .into();
    };
    let total = cases + reports + watches;
    if total == 0 {
        return "Ningún caso, informe ni seguimiento de este espacio de trabajo usa sus datos."
            .into();
    }
    let part = |n: usize, one, many| (n > 0).then(|| fmt::count(n as i64, one, many));
    let parts: Vec<String> = [
        part(cases, "caso", "casos"),
        part(reports, "informe", "informes"),
        part(watches, "seguimiento programado", "seguimientos programados"),
    ]
    .into_iter()
    .flatten()
    .collect();
    let about = match (counts.tenant_counts_capped, sources > 1 && total > 1) {
        (true, _) => "Al menos ",
        (false, true) => "Hasta ",
        (false, false) => "",
    };
    let verb = if total == 1 { "usa" } else { "usan" };
    format!("{about}{} de este espacio de trabajo {verb} sus datos.", together(&parts, "y"))
}

const fn tab(kind: Work) -> &'static str {
    match kind {
        Work::Report => "informes",
        Work::Case | Work::Watch => "",
    }
}
