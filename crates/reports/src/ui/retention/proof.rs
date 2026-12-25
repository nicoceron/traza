//! The receipt of what was removed from a case.

use traza_db::Names;
use traza_kit::{fmt, time};
use traza_web::{
    Caller, Html, Out, Page, Path, Routes, html,
    ui::{self, Column, cell},
};

use super::{href, page, stays, taken};
use crate::retention::{self, Outcome, Progress};

pub(super) fn routes() -> Routes {
    Routes::new().page("/lifecycle/informes/{case}/comprobante", receipt)
}

/// A receipt that can be printed: each removal with its files, and what stays.
async fn receipt(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let (kept, names) = caller.read(|tx| Ok((retention::of_case(tx, &case)?, tx.names()?)))?;
    let body = if kept.removals.is_empty() {
        ui::empty(
            "Nadie ha borrado informes de este caso",
            "Cuando alguien lo haga, aquí queda el comprobante.",
            ui::btn(&href(&case, ""), "Ver los informes del caso"),
        )
    } else {
        html! { div.stack {
            (ui::facts([("Caso", html! { (kept.title) })]))
            @for one in &kept.removals { (proof(one, &names)) }
            (stays())
        } }
    };
    let print = html! {
        @if !kept.removals.is_empty() { button.btn type="button" data-print { "Imprimir o guardar en PDF" } }
    };
    Ok(page("Comprobante del borrado", &case, Some(&kept.title)).actions(print).body(body))
}

fn proof(one: &Progress, names: &Names) -> Html {
    let order = &one.admission;
    let left = one.left().count();
    let (copies, originals): (Vec<_>, Vec<_>) =
        order.plan.family.iter().partition(|member| member.parent_report_id.is_some());
    html! {
        section {
            h2 { (taken(&order.plan.family)) }
            (ui::facts([
                ("Cuándo", html! { (time::moment(order.created_at)) }),
                ("Quién", html! { (names.of(&order.created_by)) }),
                ("Por qué", html! { (order.reason) }),
                ("Archivos", html! {
                    @if one.completed { (fmt::count(order.plan.artifact_count as i64, "archivo borrado", "archivos borrados")) ", " (fmt::bytes(order.plan.artifact_bytes)) }
                    @else { @if left == 1 { "Falta" } @else { "Faltan" } " " (left) " de " (order.plan.artifact_count) }
                }),
            ]))
            (ui::table([Column::new("Archivo"), Column::new("Qué pasó"), Column::new("Huella del contenido")])
                .caption("Archivos de este borrado")
                .rows(originals.iter().chain(&copies).flat_map(|member| member.artifacts.iter().map(move |file| {
                    let seen = one.of(&member.report_id, file.kind);
                    let state = seen.map_or(Outcome::Failed, |seen| seen.outcome);
                    let copy = member.parent_report_id.is_some() && order.plan.family.len() > 1;
                    vec![
                        cell(html! { (file.kind.label()) @if copy { " de una copia" } br; span.muted { (fmt::bytes(file.object.size_bytes)) } }),
                        cell(html! { (state.label()) @if let Some(seen) = seen { br; span.muted { (time::moment(seen.recorded_at)) } } }),
                        cell(html! { code { (file.object.sha256.hex_digest) } }),
                    ]
                }))))
            p.muted { "Sello del comprobante " code { (order.sha256) } }
        }
    }
}
