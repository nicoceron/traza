//! Removing the files that other companies handed in: what can go, what is kept and why.
//!
//! Whoever does this may not be able to open the case, so files are named by what was asked for
//! and never by their own name.

use serde::Deserialize;
use traza_kit::{At, Digest, Error, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Item, Mark, Section, Tab, Tone},
};

use super::danger_form;
use crate::{
    api,
    document::{Deletion, Quarantine, Reason},
    retention::{self, Blocker, Kept, MAX_LISTED, Plan, Retire},
};

const ROOT: &str = "/lifecycle/documentos";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(ROOT, list)
        .page("/lifecycle/documentos/{document}", one)
        .form("/lifecycle/documentos/{document}", retire)
}

fn tabs() -> Html {
    ui::tabs(
        "Qué se conserva y qué se elimina",
        &[
            Tab::new("/lifecycle", "Casos"),
            Tab::new(ROOT, "Documentos"),
            Tab::new("/lifecycle/informes", "Informes"),
        ],
    )
}

/// The three situations a file can be in.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
enum Standing {
    Listos,
    Conservados,
    Eliminados,
}

impl Standing {
    fn of(kept: &Kept) -> Self {
        match kept.blockers.as_slice() {
            [] => Self::Listos,
            found if found.contains(&Blocker::Removed) => Self::Eliminados,
            _ => Self::Conservados,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filter {
    estado: Option<Standing>,
}
unchecked!(Filter);

async fn list(caller: Caller, Query(q): Query<Filter>) -> Out<Page> {
    let files = caller.read(retention::kept)?;
    let count = |state| files.iter().filter(|file| Standing::of(file) == state).count();
    let (ready, held, gone) =
        (count(Standing::Listos), count(Standing::Conservados), count(Standing::Eliminados));
    // Without a choice, the page opens on what needs someone.
    let shown =
        q.estado.unwrap_or(if ready > 0 { Standing::Listos } else { Standing::Conservados });
    let chips = [
        (Some("listos"), format!("Se pueden eliminar ({ready})")),
        (Some("conservados"), format!("Se conservan ({held})")),
        (Some("eliminados"), format!("Eliminados ({gone})")),
    ];
    let current = match shown {
        Standing::Listos => "listos",
        Standing::Conservados => "conservados",
        Standing::Eliminados => "eliminados",
    };
    let nothing = match shown {
        Standing::Listos => "Ningún archivo cumple todavía las condiciones para eliminarse.",
        Standing::Conservados => "No hay archivos esperando a que termine su plazo.",
        Standing::Eliminados => "No se ha eliminado ninguno.",
    };
    let rows: Vec<_> = files.iter().filter(|file| Standing::of(file) == shown).collect();
    let body = html! {
        (tabs())
        @if files.is_empty() {
            (ui::empty(
                "Todavía no hay archivos de otras empresas",
                "Aquí aparecen los documentos que otras empresas entregan al responder un formulario. Los que sube tu equipo se eliminan desde su caso.",
                ui::btn("/cases", "Ver los casos"),
            ))
        } @else {
            section {
                (ui::chips("estado", Some(current), &chips))
                @if rows.is_empty() { p.muted { (nothing) } } @else {
                    h2.sr { (fmt::count(rows.len() as i64, "documento", "documentos")) }
                    (ui::items(rows.into_iter().map(entry)))
                }
                @if files.len() == MAX_LISTED {
                    p.muted { "Se muestran los " (fmt::int(MAX_LISTED as i64)) " archivos más antiguos. Al eliminar algunos aparecen los siguientes." }
                }
            }
            section {
                h2 { "Cuándo se puede eliminar un archivo" }
                ul {
                    li { "El caso está restringido, así que nadie sigue trabajando en él." }
                    li { "Ya pasó la fecha hasta la que se decidió conservarlo." }
                    li { "No hay una orden de conservarlo." }
                }
                p.muted { "Las tres cosas se cambian en la pestaña Casos. Los archivos que sube tu equipo se eliminan desde su caso." }
            }
        }
    };
    Ok(Page::new("Documentos de otras empresas", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/lifecycle", "Conservar y eliminar")
        .lead("Lo que entregaron al responder un formulario y hasta cuándo hay que guardarlo.")
        .body(body))
}

fn entry(kept: &Kept) -> Item {
    let document = &kept.document;
    let state = match Standing::of(kept) {
        Standing::Listos => ui::mark(Mark::Due, "Se puede eliminar"),
        Standing::Conservados => ui::mark(Mark::Full, "Se conserva"),
        Standing::Eliminados if document.quarantine == Quarantine::Deleted => {
            ui::mark(Mark::Stop, "Eliminado")
        }
        Standing::Eliminados => ui::mark(Mark::Half, "Eliminando"),
    };
    let item = Item::new(format!("{ROOT}/{}", document.document_id), kept.label.as_str())
        .meta(&kept.case_title)
        .meta(format!("Entregado el {}", time::date(document.uploaded_at.local_date())))
        .aside(state);
    match (&document.deletion, kept.blockers.first()) {
        (Some(gone), _) => {
            item.meta(format!("Se eliminó el {}", time::date(gone.requested_at.local_date())))
        }
        (None, Some(Blocker::NotDue)) => match kept.lifecycle.retain_until {
            Some(until) => {
                item.body(format!("Se conserva hasta el {}.", time::date(until.local_date())))
            }
            None => item,
        },
        (None, Some(blocker)) => item.body(blocker.label()),
        (None, None) => item,
    }
}

async fn one(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (kept, plan, names) = caller.read(|tx| {
        let kept = retention::kept_one(tx, &id)?;
        Ok((kept, retention::plan(tx, &id)?, tx.names()?))
    })?;
    let document = &kept.document;
    let body = html! {
        div.narrow.stack {
            @match &document.deletion {
                Some(gone) => (receipt(gone, names.of(&gone.requested_by))),
                None if plan.eligible => {
                    (effects(&plan))
                    (command(&plan))
                }
                None => {
                    (reasons(&kept, &plan))
                    (effects(&plan))
                }
            }
            section {
                h2 { "El documento" }
                (ui::facts([
                    ("Caso", html! { (kept.case_title) }),
                    ("Entregado", html! { (time::moment(document.uploaded_at)) }),
                    ("Tipo", html! { (document.media_type.label()) ", " (fmt::bytes(document.object.size_bytes)) }),
                    ("Plazo de conservación", html! { @match deadline(&kept) {
                        Some(until) => (time::date(until.local_date())),
                        None => "Sin fecha",
                    } }),
                ]))
                (ui::more("Datos para una auditoría", ui::facts_lines([
                    ("Número del documento", html! { code { (document.document_id) } }),
                    ("Huella del archivo", html! { code { (document.object.sha256) } }),
                    ("Huella de la entrega", html! { @if let Some(sha) = &plan.submission_sha256 { code { (sha) } } }),
                    ("Versiones guardadas", html! { (fmt::int(plan.document_revisions)) }),
                ])))
            }
        }
    };
    Ok(Page::new(kept.label.as_str(), Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/lifecycle", "Conservar y eliminar")
        .crumb(ROOT, "Documentos")
        .lead(html! { "Lo entregó otra empresa en el caso «" (kept.case_title) "»." })
        .body(body))
}

/// Until when it is kept, or was kept when someone removed it.
fn deadline(kept: &Kept) -> Option<At> {
    let bound = kept.document.deletion.as_ref().and_then(|gone| gone.retention.as_ref());
    bound.map(|bound| bound.retain_until).or(kept.lifecycle.retain_until)
}

fn reasons(kept: &Kept, plan: &Plan) -> Html {
    let held: Vec<_> = kept.lifecycle.held().collect();
    ui::notice(
        Tone::Info,
        "Todavía no se puede eliminar",
        html! {
            ul { @for blocker in &plan.blockers {
                li {
                    @match (blocker, kept.lifecycle.retain_until) {
                        (Blocker::NotDue, Some(until)) => { "Hay que conservarlo hasta el " (time::date(until.local_date())) "." }
                        _ => (blocker.label()),
                    }
                    @if *blocker == Blocker::Held { @for hold in &held { br; "«" (hold.reason) "»" } }
                }
            } }
            div.row { (ui::small_btn("/lifecycle", "Ver los casos")) }
        },
    )
}

fn effects(plan: &Plan) -> Html {
    html! {
        section {
            h2 { "Qué se borra al eliminarlo" }
            ul {
                li { "El archivo, de " (fmt::bytes(plan.object_size_bytes)) ", y su nombre." }
                @if plan.content_rows > 1 {
                    li { "El texto que Traza leyó de él y los datos que alguien anotó. Son " (fmt::int(plan.content_rows)) " registros." }
                }
            }
            h3 { "Qué queda" }
            ul {
                li { "Que se entregó, quién lo eliminó, cuándo y por qué." }
                li { "Las huellas que prueban qué archivo era, sin mostrar lo que decía." }
                li { "Las copias que alguien haya descargado y los respaldos del servidor. Esas hay que borrarlas aparte." }
            }
        }
    }
}

fn command(plan: &Plan) -> Html {
    let form = danger_form(
        &format!("{ROOT}/{}", plan.document_id),
        "Eliminar este documento",
        html! {
            (ui::hidden("version", plan.document_revision))
            (ui::hidden("plan", &plan.sha256))
            (ui::textarea("reason", "Por qué se elimina").max(2000)
                .placeholder("Terminó el plazo de conservación del caso.").hint("Al menos 10 caracteres. Queda en el registro."))
            (ui::check("sure", "Entiendo que no se puede deshacer", false, None))
        },
    );
    html! { section { h2 { "Eliminar" } (form) } }
}

fn receipt(gone: &Deletion, who: &str) -> Html {
    let when = |at: At| time::moment(at);
    html! {
        (ui::notice(
            if gone.object_deleted { Tone::Good } else { Tone::Review },
            if gone.object_deleted { "El documento se eliminó" } else { "El texto ya se borró y falta borrar el archivo" },
            html! {
                p { (gone.reason) }
                @if !gone.object_deleted { p { "Traza lo sigue intentando. Hasta que esta página lo confirme, el archivo puede seguir en el disco." } }
            },
        ))
        section {
            h2 { "Comprobante" }
            (ui::facts([
                ("Lo eliminó", html! { (who) }),
                ("Fecha", html! { (when(gone.requested_at)) }),
                ("Nombre, textos y datos", html! { (fmt::count(gone.content_rows_removed, "registro borrado", "registros borrados")) }),
                ("Archivo borrado", html! { @match gone.object_deleted_at {
                    Some(at) => (when(at)),
                    None => "Pendiente",
                } }),
            ]))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Removal {
    version: i64,
    plan: Digest,
    reason: Reason,
    #[serde(default)]
    sure: bool,
}
unchecked!(Removal);

async fn retire(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Removal>,
) -> Out<Response> {
    if !form.sure {
        return Err(Error::validation(Some("sure".into()), "REMOVAL_CONFIRMATION_REQUIRED").into());
    }
    let body = Retire {
        expected_revision: form.version,
        plan_sha256: form.plan,
        confirm_document_id: traza_cases::ident(&id)?,
        reason: form.reason,
    };
    api::retention::remove(&caller, &id, &body, &key).await?;
    Ok(redirect_with(format!("{ROOT}/{id}"), "Documento eliminado"))
}
