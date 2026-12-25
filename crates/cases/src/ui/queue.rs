//! What needs a person, most urgent first.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Digest, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options, redirect_with,
    ui::{self, Mark, Section},
};

use super::{
    assign::{here, others, place, selectable, tick},
    href, words,
};
use crate::{
    Cases,
    queue::{self, Acknowledge, Assignment, Freshness, QueueFilters, QueueItem, Seen},
    work::{Disposition, Kind},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/review-queue", list).form("/review-queue/visto/{case}", seen)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filters {
    #[serde(default)]
    q: Str<0, 120>,
    de: Option<Assignment>,
    tipo: Option<Kind>,
    estado: Option<Disposition>,
    evidencia: Option<Freshness>,
    vistos: Option<Seen>,
    #[serde(default)]
    vencidos: bool,
    cursor: Option<String>,
}
unchecked!(Filters);

async fn list(caller: Caller, Query(q): Query<Filters>) -> Out<Page> {
    let defaults = QueueFilters::default();
    let filters = QueueFilters {
        query: q.q,
        kind: q.tipo,
        assignment: q.de.unwrap_or(defaults.assignment),
        owner: Str::default(),
        review_state: q.estado,
        overdue: q.vencidos,
        freshness: q.evidencia.unwrap_or(defaults.freshness),
        acknowledged: q.vistos.unwrap_or(defaults.acknowledged),
    };
    let narrowed = filters.freshness != defaults.freshness
        || filters.acknowledged != defaults.acknowledged
        || filters.review_state.is_some()
        || filters.kind.is_some()
        || filters.overdue;
    let (page, names, team) = caller.read(|tx| {
        let page = queue::list(tx, &filters, q.cursor.as_deref(), 25)?;
        Ok((page, tx.names()?, tx.people()?))
    })?;
    let edits = caller.can("case:write");
    let hands = edits && others(&team);
    let body = html! {
        div id="cola" .stack {
            @if page.items.is_empty() {
                (nothing(&filters))
            } @else {
                h2 data-say { (fmt::count(page.total, "caso", "casos")) " en esta lista" }
                @let list = html! { ul.items { @for item in &page.items { (entry(item, &names, edits, hands)) } } };
                @if hands { (selectable(list, &team)) } @else { (list) }
                @for item in &page.items { @if edits { (dismiss(item)) } }
                (ui::pager(page.next_cursor.as_deref()))
            }
        }
    };
    Ok(Page::new("Por revisar", Section::Review)
        .lead("Primero lo obligatorio que falta o venció. El orden sale de la política de cada caso y no mide riesgo.")
        .body(html! {
            (ui::swap_form("/review-queue", "#cola", html! {
                div.filters {
                    (ui::search("q", "Buscar por título").value(&filters.query))
                    (ui::select("de", "De quién", options!(Assignment)).value(filters.assignment))
                }
                details.more open[narrowed] {
                    summary { "Más filtros" }
                    div.filters {
                        (ui::select("evidencia", "Evidencia", options!(Freshness)).value(filters.freshness))
                        (ui::select("estado", "Decisión", options!(Disposition)).optional().placeholder("Cualquiera").maybe(filters.review_state))
                        (ui::select("tipo", "Tipo de caso", options!(Kind)).optional().placeholder("Todos").maybe(filters.kind))
                        (ui::select("vistos", "Vistos", options!(Seen)).value(filters.acknowledged))
                        (ui::check("vencidos", "Solo con algo vencido", filters.overdue, None))
                    }
                }
            }))
            (body)
        }))
}

/// An empty list says what was looked at and when. It never says that everything is fine.
fn nothing(filters: &QueueFilters) -> Html {
    let whole = filters.assignment == Assignment::All && filters.acknowledged == Seen::All;
    let looked = html! {
        "Traza buscó en «" (filters.assignment.label()) "» el " (time::moment(At::now())) "."
        @if filters.acknowledged == Seen::Hide { " Lo que marcaste como visto no aparece." }
    };
    ui::empty(
        "Ningún caso en esta lista",
        looked,
        html! {
            @if !whole { (ui::btn("/review-queue?de=all&vistos=all", "Ver todo el equipo")) }
            (ui::btn("/cases", "Ver todos los casos"))
        },
    )
}

fn entry(item: &QueueItem, names: &Names, edits: bool, hands: bool) -> Html {
    let today = time::today();
    html! {
        li {
            div {
                div.option {
                    @if hands { (tick(&item.case_id, item.revision, &item.work_sha256, &item.title)) }
                    h3 { a href=(href(&item.case_id, "")) { (item.title) } }
                }
                div.meta {
                    (reasons(item))
                    span { (item.kind.label()) }
                    @if !item.decision_expired { (words::disposition(item.review_state)) }
                    span { (names.of(&item.owner)) }
                }
                @if !item.tasks.is_empty() {
                    ul { @for task in item.tasks.iter().take(3) {
                        li { (words::task(&task.title)) ", " (names.of(&task.owner)) @if let Some(day) = task.due_date { ", " (time::due(day, today)) } }
                    } }
                }
            }
            div.aside {
                @if item.acknowledged { span.muted { "Visto" } }
                @else if edits { (ui::button_dialog(&format!("visto-{}", item.case_id), "Marcar visto", "small")) }
            }
        }
    }
}

fn reasons(item: &QueueItem) -> Html {
    let late = item.overdue_tasks;
    html! {
        (words::waits(item.missing_required, item.stale_required, item.candidate_findings))
        @if late > 0 { (ui::mark(Mark::Due, &fmt::count(late, "tarea vencida", "tareas vencidas"))) }
        @if item.decision_expired { (ui::mark(Mark::Due, "Decisión vencida")) }
        @if item.priority_tier == 2 && item.overdue_tasks == 0 && !item.decision_expired { (ui::mark(Mark::Open, "Revisión de rutina")) }
    }
}

fn dismiss(item: &QueueItem) -> Html {
    ui::dialog(
        &format!("visto-{}", item.case_id),
        "Marcar como visto",
        ui::form(
            &format!("/review-queue/visto/{}", item.case_id),
            html! {
                p { "Sale de tu lista hasta que algo del caso cambie. No aprueba nada." }
                (here())
                (ui::hidden("revision", item.revision))
                (ui::hidden("work", &item.work_sha256))
                (ui::hidden("attention", &item.attention_sha256))
                (ui::textarea("reason", "Por qué puede esperar").max(1000).hint("Al menos diez caracteres."))
                (ui::submit("Marcar visto"))
            },
        ),
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct SeenForm {
    revision: i64,
    work: Digest,
    attention: Digest,
    reason: Str<10, 1000>,
    #[serde(default)]
    volver: String,
}

unchecked!(SeenForm);

async fn seen(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<SeenForm>,
) -> Out<Response> {
    let body = Acknowledge {
        expected_revision: form.revision,
        work_sha256: form.work,
        attention_sha256: form.attention,
        reason: form.reason,
    };
    caller.write(|tx| caller.get::<Cases>().acknowledge(tx, &case, &body, &key))?;
    Ok(redirect_with(place(&form.volver), "Marcado como visto"))
}
