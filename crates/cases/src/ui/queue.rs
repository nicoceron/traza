//! What needs a person, most urgent first, and handing cases over in bulk.

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Digest, Error, Identifier, List, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Req, Response, Routes, html, options,
    redirect_with,
    ui::{self, Mark, Section, Tone},
};

use super::{href, people, words};
use crate::{
    Cases,
    assign::{AssignmentPreview, ConfirmAssignment, Selected},
    queue::{self, Acknowledge, Assignment, Freshness, QueueFilters, QueueItem, Seen},
    work::{Disposition, Kind},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/review-queue", list)
        .form("/review-queue/visto/{case}", seen)
        .form("/review-queue/asignar", preview)
        .form("/review-queue/asignar/confirmar", assign)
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

/// The list a person was looking at, so an action returns to it. Unknown names are dropped.
fn place(query: &str) -> String {
    const NAMES: [&str; 7] = ["q", "de", "tipo", "estado", "evidencia", "vistos", "vencidos"];
    let kept = url::form_urlencoded::parse(query.as_bytes())
        .filter(|(name, _)| NAMES.contains(&name.as_ref()));
    let query = url::form_urlencoded::Serializer::new(String::new()).extend_pairs(kept).finish();
    if query.is_empty() { "/review-queue".into() } else { format!("/review-queue?{query}") }
}

/// Carries [`place`] through a form.
fn here() -> Html {
    ui::hidden("volver", Req::current().map(|req| req.query.clone()).unwrap_or_default())
}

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
    let body = html! {
        div id="cola" .stack {
            @if page.items.is_empty() {
                (nothing(&filters))
            } @else {
                form.stack method="post" action="/review-queue/asignar" {
                    input type="hidden" name="_key" value=(traza_db::Key::random().as_str());
                    (here())
                    ul.items { @for item in &page.items { (entry(item, &names, edits)) } }
                    @if edits && team.len() > 1 {
                        div.row.end {
                            (ui::select("target", "Pasar los marcados a", people(&team, |person| person.can("case:write"))))
                            button.btn type="submit" { "Revisar el cambio" }
                        }
                    }
                }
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

fn entry(item: &QueueItem, names: &Names, edits: bool) -> Html {
    let today = time::today();
    html! {
        li {
            div {
                div.option {
                    @if edits {
                        input type="checkbox" name="case" value=(format!("{}|{}|{}", item.case_id, item.revision, item.work_sha256)) aria-label={ "Marcar " (item.title) };
                    }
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
                        li { (task.title) ", " (names.of(&task.owner)) @if let Some(day) = task.due_date { ", " (time::due(day, today)) } }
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
    let due = |count: i64, one: &str, many: &str| {
        html! { @if count > 0 { (ui::mark(Mark::Due, &fmt::count(count, one, many))) } }
    };
    html! {
        (due(item.missing_required, "verificación sin evidencia", "verificaciones sin evidencia"))
        (due(item.stale_required, "evidencia vencida", "evidencias vencidas"))
        (due(item.candidate_findings, "posible coincidencia", "posibles coincidencias"))
        (due(item.overdue_tasks, "tarea vencida", "tareas vencidas"))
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

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Marked {
    target: Identifier,
    #[serde(default)]
    case: Vec<String>,
    #[serde(default)]
    volver: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Confirmed {
    target: Identifier,
    preview: Digest,
    #[serde(default)]
    case: Vec<String>,
    #[serde(default)]
    volver: String,
}
unchecked!(SeenForm, Marked, Confirmed);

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

/// The marked cases with the exact version that was on screen, in a stable order.
fn marked(cases: &[String]) -> traza_kit::Result<List<Selected, 50>> {
    let mut items = BTreeMap::new();
    for text in cases {
        let mut parts = text.split('|');
        let item = (|| {
            Some(Selected {
                case_id: Identifier::new(parts.next()?).ok()?,
                revision: parts.next()?.parse().ok()?,
                sha256: Digest::new(parts.next()?).ok()?,
            })
        })();
        let item = item.ok_or_else(|| {
            Error::validation(Some("case".into()), "ASSIGNMENT_SELECTION_REQUIRED")
        })?;
        items.insert(item.case_id.to_string(), item);
    }
    if items.is_empty() {
        return Err(Error::validation(Some("case".into()), "ASSIGNMENT_SELECTION_REQUIRED"));
    }
    List::new(items.into_values().collect())
        .map_err(|code| Error::validation(Some("case".into()), code))
}

async fn preview(caller: Caller, Form(_, form): Form<Marked>) -> Out<Page> {
    let items = marked(&form.case)?;
    let (preview, names) = caller.read(|tx| {
        let cases = caller.get::<Cases>();
        Ok((cases.preview_assignment(tx, &form.target, &items)?, tx.names()?))
    })?;
    Ok(Page::new("Pasar casos a otra persona", Section::Review)
        .crumb("/review-queue", "Por revisar")
        .body(confirm(&preview, &names, &form)))
}

fn confirm(preview: &AssignmentPreview, names: &Names, form: &Marked) -> Html {
    let target = names.of(&preview.target_owner);
    html! {
        section.narrow.stack {
            h2 { (fmt::count(preview.items.len() as i64, "caso pasa", "casos pasan")) " a " (target) }
            (ui::table(["Caso", "Hoy a cargo de"]).rows(preview.items.iter().map(|item| {
                vec![ui::cell(html! { a href=(href(&item.case_id, "")) { (item.title) } }), names.of(&item.owner).into()]
            })))
            (ui::note(Tone::Info, "", "Solo cambia la persona a cargo. Las decisiones y revisiones quedan como están."))
            (ui::form("/review-queue/asignar/confirmar", html! {
                (ui::hidden("target", &preview.target_owner))
                (ui::hidden("preview", &preview.sha256))
                (ui::hidden("volver", &form.volver))
                @for case in &form.case { (ui::hidden("case", case)) }
                div.row {
                    button.btn.main type="submit" { "Pasar los casos" }
                    (ui::link_btn(&place(&form.volver), "Volver sin cambiar"))
                }
            }))
        }
    }
}

async fn assign(caller: Caller, Form(key, form): Form<Confirmed>) -> Out<Response> {
    let body = ConfirmAssignment {
        target_owner: form.target,
        items: marked(&form.case)?,
        preview_sha256: form.preview,
    };
    let receipt = caller.write(|tx| caller.get::<Cases>().assign(tx, &body, &key))?;
    let done = fmt::count(receipt.items.len() as i64, "caso asignado", "casos asignados");
    Ok(redirect_with(place(&form.volver), done))
}
