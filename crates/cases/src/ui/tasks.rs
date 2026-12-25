//! What has to be done in a case and who does it.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Error, Identifier, List, Note, Str, Text, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Mark},
};

use super::{back, desk::Desk, words};
use crate::{
    Cases,
    work::{Task, TaskStatus},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/tareas", tasks)
        .form("/cases/{case}/tareas", add)
        .form("/cases/{case}/tareas/{task}", close)
}

async fn tasks(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let desk = Desk::load(&caller, &case)?;
    let list = &desk.work.content.tasks;
    let mut open: Vec<_> = desk.work.content.open_tasks().collect();
    open.sort_by_key(|task| task.due_date.unwrap_or(NaiveDate::MAX));
    let closed: Vec<_> = list.iter().filter(|task| task.status != TaskStatus::Open).collect();
    let edits = caller.can("case:write");
    Ok(desk.page(html! {
        div.split {
            section {
                h2 { "Pendientes" }
                @if open.is_empty() {
                    p.muted { "No hay tareas abiertas en este caso." }
                } @else {
                    div.stack { @for task in &open { (pending(&desk, task, &caller)) } }
                }
                @if !closed.is_empty() {
                    (ui::more(&traza_kit::fmt::count(closed.len() as i64, "tarea cerrada", "tareas cerradas"), html! {
                        ul.items { @for task in closed { li id=(task.task_id) { div {
                            h3 { (words::task(&task.title)) }
                            p { (task.receipt) }
                            div.meta {
                                (ui::mark(if task.status == TaskStatus::Done { Mark::Full } else { Mark::Stop }, task.status.label()))
                                span { (desk.names.of(&task.owner)) }
                            }
                        } } } }
                    }))
                }
            }
            @if edits {
                aside { section {
                    h2 { "Agregar una tarea" }
                    (desk.long_form("tareas", "Una tarea nueva", html! {
                        (ui::text("title", "Qué hay que hacer").max(1000).placeholder("Pedir el certificado vigente"))
                        (desk.person("owner", "Responsable").value(&caller.viewer.principal))
                        (ui::date("due", "Fecha límite").optional())
                        (ui::submit("Agregar tarea"))
                    }))
                } }
            }
        }
    }))
}

fn pending(desk: &Desk, task: &Task, caller: &Caller) -> Html {
    let mine = *task.owner == *caller.viewer.principal;
    html! {
        article id=(task.task_id) {
            h3 { (words::task(&task.title)) }
            div.row {
                @if let Some(day) = task.due_date { (words::deadline(day)) }
                @else { (ui::mark(Mark::Open, "Sin fecha límite")) }
                span.muted { (desk.names.of(&task.owner)) }
                @if let Some(asked) = &task.escalation {
                    (ui::link_btn(&desk.href(&words::check_place(&asked.basis.check_id)), if mine { "Resolver la revisión" } else { "Ver la revisión" }))
                }
            }
            @if caller.can("case:write") && task.escalation.is_none() {
                (ui::more("Cerrar esta tarea", desk.long_form(&format!("tareas/{}", task.task_id), &format!("El cierre de {}", excerpt(&task.title, 200)), html! {
                    (ui::radios("status", "Cómo terminó", &options!(TaskStatus)[1..], TaskStatus::Done.as_str()))
                    (ui::textarea("receipt", "Qué lo demuestra").max(4000)
                        .hint("Un número de radicado, un enlace o lo que respondieron."))
                    (ui::submit("Cerrar tarea"))
                })))
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewTask {
    revision: i64,
    title: Text,
    owner: Identifier,
    due: Option<NaiveDate>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct CloseTask {
    revision: i64,
    status: TaskStatus,
    receipt: Str<1, 4000>,
}
unchecked!(NewTask, CloseTask);

async fn add(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<NewTask>,
) -> Out<Response> {
    if form.due.is_some_and(|day| day < time::today()) {
        return Err(Error::validation(Some("due".into()), "TASK_DATE_PAST").into());
    }
    let id = crate::short_id("task-", &serde_json::json!([case, key.as_str()]))?;
    let place = format!("tareas#{id}");
    caller.write(|tx| {
        tx.member(&form.owner)?;
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let mut task = Task::new(id, form.title, form.owner);
            task.due_date = form.due;
            task.evidence_ids = List::default();
            content.tasks.try_push(task).map_err(crate::full("tareas"))
        })
    })?;
    Ok(back(&case, &place, "Tarea agregada"))
}

async fn close(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<CloseTask>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let task = content.tasks.as_mut_slice().iter_mut().find(|task| *task.task_id == *id);
            let task = task.ok_or_else(|| {
                Error::missing("TASK_NOT_FOUND", "Esa tarea ya no está en el caso.")
            })?;
            task.status = form.status;
            task.receipt = Note::clip(&*form.receipt);
            Ok(())
        })
    })?;
    Ok(back(&case, &format!("tareas#{id}"), "Tarea cerrada"))
}
