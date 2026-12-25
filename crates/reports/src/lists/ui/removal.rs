//! Erasing for good: the content of a list whose term ended, or one person from every version.
//! Both show what would go before anything goes, and leave a receipt that can be printed.

use serde::Deserialize;
use traza_kit::{At, Digest, Identifier, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html,
    ui::{self, Tone},
};

use super::{Frame, back, changed};
use crate::lists::{
    erasure::{self, Erase, FoundIn, Request},
    purge::{self, Purge},
    search,
};

pub fn routes() -> Routes {
    Routes::new()
        .page("/lists/{list}/borrar", purge_plan)
        .form("/lists/{list}/borrar", run_purge)
        .page("/lists/{list}/comprobante", purge_receipt)
        .page("/lists/{list}/entradas/{entry}/borrar", erasure_plan)
        .form("/lists/{list}/entradas/{entry}/borrar", run_erasure)
        .page("/lists/{list}/entradas/{entry}/comprobante", erasure_receipt)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PurgeForm {
    revision: i64,
    plan: Digest,
    #[serde(default)]
    entry_content_only_acknowledged: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EraseForm {
    plan: Digest,
    request_reference: Request,
    #[serde(default)]
    acknowledged: bool,
}
unchecked!(PurgeForm, EraseForm);

fn reasons(labels: &[String]) -> Html {
    ui::notice(
        Tone::Warn,
        "Todavía no se puede borrar",
        html! { ul { @for label in labels { li { (label) } } } },
    )
}

/// What an erasure never reaches, said the same way before and after it.
fn beyond() -> Html {
    html! {
        li { "Las copias de seguridad anteriores, hasta que se reemplacen" }
        li { "Los archivos que alguien haya descargado de esta lista" }
    }
}

async fn purge_plan(caller: Caller, Path(list): Path<String>) -> Out<Page> {
    let (frame, plan) = caller.read(|tx| Ok((Frame::open(tx, &list)?, purge::plan(tx, &list)?)))?;
    let blockers = plan.blockers.iter().map(|blocker| match blocker {
        purge::Blocker::NotDue => {
            format!("Se conserva hasta el {}.", time::date(frame.card.metadata.retain_until))
        }
        other => other.label().into(),
    });
    let blockers: Vec<_> = blockers.collect();
    Ok(frame.inner("Borrar el contenido de la lista").body(html! { div.narrow.stack {
        @if !plan.eligible { (reasons(&blockers)) }
        section {
            h2 { "Qué se borra" }
            ul {
                li { (fmt::count(plan.entry_revisions, "registro de entrada", "registros de entradas")) ", de todas las versiones" }
                li { (fmt::count(plan.match_keys, "nombre o NIT", "nombres y NIT")) " que se usan para comparar" }
            }
        }
        section {
            h2 { "Qué queda" }
            ul {
                li { "Los datos de la lista y cuántas entradas tuvo cada versión, sin decir cuáles" }
                @if plan.linked_cases > 0 {
                    li { "Lo que encontró en " (fmt::count(plan.linked_cases, "caso", "casos")) ", que sigue siendo evidencia de esa decisión" }
                }
                (beyond())
            }
        }
        @if plan.eligible {
            (ui::form(&frame.href("borrar"), html! {
                (ui::hidden("revision", plan.list_revision))
                (ui::hidden("plan", &plan.sha256))
                (ui::check("entry_content_only_acknowledged", "Entiendo qué se borra y qué queda, y que no se puede deshacer", false, None))
                div.row { button.btn.danger type="submit" { "Borrar el contenido" } (ui::link_btn(&frame.href("datos"), "Volver sin borrar")) }
            }))
        }
    } }))
}

async fn run_purge(
    caller: Caller,
    Path(list): Path<Identifier>,
    Form(key, form): Form<PurgeForm>,
) -> Out<Response> {
    let body = Purge {
        expected_revision: form.revision,
        confirm_list_id: list.clone(),
        plan_sha256: form.plan,
        entry_content_only_acknowledged: form.entry_content_only_acknowledged,
    };
    traza_kit::Check::check(&body).map_err(traza_kit::Error::from)?;
    caller.write(|tx| purge::purge(tx, &list, &body, &key))?;
    caller.db.checkpoint()?;
    Ok(back(&list, "comprobante", "Contenido borrado"))
}

async fn purge_receipt(caller: Caller, Path(list): Path<String>) -> Out<Page> {
    let (frame, receipt) =
        caller.read(|tx| Ok((Frame::open(tx, &list)?, purge::receipt(tx, &list)?)))?;
    Ok(proof(
        &frame,
        "Comprobante del borrado",
        (&receipt.removed_by, receipt.removed_at, &receipt.sha256),
        html! {
            li { (fmt::count(receipt.entry_payloads_removed, "registro de entrada", "registros de entradas")) ", de todas las versiones" }
            li { (fmt::count(receipt.match_keys_removed, "nombre o NIT", "nombres y NIT")) " que se usaban para comparar" }
        },
        html! {
            li { "Los datos de la lista y cuántas entradas tuvo cada versión" }
            li { "Lo que encontró en cada caso, como evidencia de su decisión" }
            (beyond())
        },
        html! {},
    ))
}

/// A receipt that can be printed: who, when, what went and what stays.
fn proof(
    frame: &Frame,
    title: &str,
    (by, at, sha256): (&str, At, &Digest),
    gone: Html,
    left: Html,
    more: Html,
) -> Page {
    frame
        .inner(title)
        .actions(html! { button.btn type="button" data-print { "Imprimir o guardar en PDF" } })
        .body(html! { div.narrow.stack {
            (ui::facts([
                ("Lista", html! { (frame.card.metadata.name) }),
                ("Cuándo", html! { (time::moment(at)) }),
                ("Quién", html! { (frame.names.of(by)) }),
            ]))
            (more)
            section { h2 { "Qué se borró" } ul { (gone) } }
            section { h2 { "Qué queda" } ul { (left) } }
            p.muted { "Sello del comprobante " code { (sha256) } }
        } })
}

async fn erasure_plan(caller: Caller, Path((list, entry)): Path<(String, String)>) -> Out<Page> {
    let (frame, plan, name) = caller.read(|tx| {
        let plan = erasure::plan(tx, &list, &entry)?;
        // Without a readable list the page still works, only without the name.
        let known = search::entry_history(tx, &list, &entry).unwrap_or_default();
        let name = known.into_iter().find_map(|entry| Some(entry.content?.primary_name));
        Ok((Frame::open(tx, &list)?, plan, name))
    })?;
    let part = format!("entradas/{entry}");
    let title =
        format!("Borrar a {} de todas las versiones", name.as_deref().unwrap_or("esta entrada"));
    let blockers: Vec<_> = plan.blockers.iter().map(|blocker| blocker.label().into()).collect();
    let span = if plan.first_version == plan.last_version {
        format!("la versión {}", plan.first_version)
    } else {
        format!("las versiones {} a {}", plan.first_version, plan.last_version)
    };
    Ok(frame.inner(title).body(html! { div.narrow.stack {
        p { "Úsalo cuando una persona o una empresa pide que borres sus datos y le corresponde. Si solo ya no quieres compararla, quítala de la lista." }
        @if !plan.eligible { (reasons(&blockers)) }
        section {
            h2 { "Qué se borra" }
            ul {
                li { "Su nombre, NIT, categoría, notas y fechas en " (span) }
                li { (fmt::count(plan.match_keys, "nombre o NIT", "nombres y NIT")) " que se usan para compararla" }
                @if plan.in_force && frame.open_to_changes() { li { "La lista queda en la versión " (plan.content_version + 1) ", ya sin esta entrada" } }
            }
        }
        section {
            h2 { "Qué queda" }
            ul {
                li { "Una huella que no dice quién es, para que no vuelva a entrar con un archivo" }
                (beyond())
            }
            (kept_by(&plan.cases, plan.cases_total))
        }
        @if plan.eligible {
            (ui::form(&frame.href(&format!("{part}/borrar")), html! {
                (ui::hidden("plan", &plan.sha256))
                (ui::text("request_reference", "Número de la solicitud").max(120).placeholder("PQR 1024")
                    .hint("Queda en el comprobante. No escribas el nombre de la persona."))
                (ui::check("acknowledged", "Entiendo qué se borra y qué queda, y que no se puede deshacer", false, None))
                div.row { button.btn.danger type="submit" { "Borrar de todas las versiones" } (ui::link_btn(&frame.href(&part), "Volver sin borrar")) }
            }))
        }
    } }))
}

/// Cases that found the entry keep its name, because it is part of a decision.
fn kept_by(cases: &[FoundIn], total: i64) -> Html {
    html! {
        @if !cases.is_empty() {
            h3 { "Casos que la encontraron" }
            p { "Guardan su nombre y su categoría como evidencia. Si también deben irse, revisa el plazo de cada caso." }
            ul { @for case in cases { li { a href={ "/cases/" (case.case_id) } { (case.title) } (changed(case.changed_at)) } } }
            @if total > cases.len() as i64 { p.muted { "Se muestran " (cases.len()) " de " (fmt::int(total)) "." } }
        }
    }
}

async fn run_erasure(
    caller: Caller,
    Path((list, entry)): Path<(String, String)>,
    Form(key, form): Form<EraseForm>,
) -> Out<Response> {
    let body = Erase {
        plan_sha256: form.plan,
        request_reference: form.request_reference,
        acknowledged: form.acknowledged,
    };
    traza_kit::Check::check(&body).map_err(traza_kit::Error::from)?;
    caller.write(|tx| erasure::run(tx, &list, &entry, &body, &key))?;
    caller.db.checkpoint()?;
    Ok(back(&list, &format!("entradas/{entry}/comprobante"), "Entrada borrada"))
}

async fn erasure_receipt(caller: Caller, Path((list, entry)): Path<(String, String)>) -> Out<Page> {
    let (frame, receipt) =
        caller.read(|tx| Ok((Frame::open(tx, &list)?, erasure::receipt(tx, &list, &entry)?)))?;
    let cases = receipt.cases_total;
    Ok(proof(
        &frame,
        "Comprobante de la solicitud",
        (&receipt.removed_by, receipt.removed_at, &receipt.sha256),
        html! {
            li { (fmt::count(receipt.entry_payloads_removed, "registro", "registros")) " con su nombre, NIT, categoría, notas y fechas" }
            li { (fmt::count(receipt.match_keys_removed, "nombre o NIT", "nombres y NIT")) " que se usaban para compararla" }
        },
        html! {
            li { "Una huella que no dice quién es, para que no vuelva a entrar con un archivo" }
            @if cases > 0 { li { "El nombre y la categoría en " (fmt::count(cases, "caso que la encontró", "casos que la encontraron")) ", como evidencia de su decisión" } }
            (beyond())
        },
        ui::facts([
            ("Solicitud", html! { (receipt.request_reference) }),
            (
                "Versiones",
                html! { "De la " (receipt.first_version) " a la " (receipt.last_version) },
            ),
        ]),
    ))
}
