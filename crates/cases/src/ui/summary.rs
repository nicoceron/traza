//! The first page of a case: what it asks, what is missing and who is on it.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Identifier, List, Str, Text, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes,
    axum::response::IntoResponse,
    html, options, redirect,
    ui::{self, Section, Tone},
};

use super::{Sheet, back, changes, desk::Desk, href, words};
use crate::{
    Cases, Readiness,
    folder::{self, AddNote, CaseStatus, Folder},
    lifecycle::{self, Lifecycle},
    work::{Disposition, Kind, Offering, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}", summary)
        .form("/cases/{case}/alcance", rescope)
        .form("/cases/{case}/notas", note)
        .form("/cases/{case}/responsable", hand_over)
        .form("/cases/{case}/estado", status)
}

async fn summary(caller: Caller, Path(case): Path<String>) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let (started, purchases) = caller.read(|tx| {
        tx.require("case:read")?;
        folder::visible(tx, &case)?;
        let holds = |table: &str| {
            tx.exists(
                &format!("SELECT 1 FROM {table} WHERE tenant_id = ? AND case_id = ?"),
                (tx.tenant()?, &case),
            )
        };
        Ok((holds("work_revision")?, holds("cases_opportunity_evidence")?))
    })?;
    // Saved purchases without analysis open where the analysis starts.
    if !started && purchases {
        return Ok(redirect(href(&case, "opportunity")));
    }
    if !started {
        return Ok(plain(&caller, &case)?.into_response());
    }
    let keeps = caller.can("case:lifecycle");
    let (desk, ready, folder, steps, kept) = caller.read(|tx| {
        let desk = Desk::open(tx, &case, cases)?;
        let ready = cases.readiness(tx, &case)?;
        let steps = changes::steps(tx, cases, &case, None, 5)?.items;
        let kept = keeps.then(|| lifecycle::get(tx, &case)).transpose()?;
        Ok((desk, ready, folder::open(tx, &case)?, steps, kept))
    })?;
    let edits = caller.can("case:write");
    let work = &desk.work;
    let recent: Vec<_> = steps
        .iter()
        .map(|step| {
            let version = desk.href(&format!("historial/{}", step.revision));
            let title =
                html! { a href=(version) { (step.who) " guardó la versión " (step.revision) } };
            (step.at, title, step.detail())
        })
        .collect();
    let note = edits.then(|| {
        let path = href(&case, "notas");
        desk.left().form(&path, "notas", "Una nota", None, note_fields())
    });
    let page = desk.page(html! {
        (desk.left().notice())
        div.split {
            div.stack {
                (missing(&desk, cases, &ready))
                (scope(&desk, edits))
                (notes(&desk.names, &folder, &work.content.note, note))
            }
            aside.stack {
                section {
                    h2 { "El caso" }
                    (ui::facts_lines([
                        ("Tipo", html! { (work.kind.label()) }),
                        ("Estado", words::status(work)),
                        ("Responsable", html! { (desk.names.of(&work.content.owner)) }),
                        ("Carpeta", html! { (folder.summary.status.label()) }),
                        ("Abierto", html! { (time::date(folder.created_at.local_date())) }),
                    ]))
                    @if let Some(kept) = &kept { (conservation(kept)) }
                    @if edits {
                        div.row {
                            (ui::button_dialog("responsable", "Cambiar responsable", "small"))
                            (ui::button_dialog("estado", "Cambiar carpeta", "small"))
                        }
                        (ui::dialog("responsable", "Cambiar responsable", desk.form("responsable", html! {
                            (desk.person("owner", "Nueva persona a cargo").value(&work.content.owner))
                            (ui::submit("Cambiar"))
                        })))
                        (status_dialog(&folder))
                    }
                }
                section {
                    h2 { "Últimos cambios" }
                    (ui::history(&recent))
                    (ui::link_btn(&desk.href("historial"), "Ver todo el historial"))
                }
            }
        }
    });
    Ok(page.into_response())
}

/// Until when the case is kept, for people who may change it.
fn conservation(kept: &Lifecycle) -> Html {
    let held = kept.held().count() as i64;
    html! {
        p {
            a href={ "/lifecycle/" (kept.case_id) } { "Conservación" } " "
            span.muted {
                (super::lifecycle::until(kept.retain_until).to_lowercase())
                @if held > 0 { ", " (fmt::count(held, "orden de conservar", "órdenes de conservar")) }
            }
        }
    }
}

fn status_dialog(folder: &Folder) -> Html {
    let form = html! {
        (ui::radios("status", "La carpeta queda", &options!(CaseStatus), folder.summary.status.as_str()))
        p.muted { "Cerrar la carpeta no cambia la decisión ni borra nada." }
        (ui::submit("Guardar"))
    };
    let action = href(&folder.summary.case_id, "estado");
    ui::dialog("estado", "Estado de la carpeta", ui::form(&action, form))
}

/// A folder opened without choosing companies or purchases. It holds notes, not a decision.
fn plain(caller: &Caller, case: &str) -> Out<Page> {
    let (folder, names) = caller.read(|tx| Ok((folder::open(tx, case)?, tx.names()?)))?;
    let edits = caller.can("case:write");
    let summary = &folder.summary;
    // Drafts belong to cases with an analysis, so here the browser asks before leaving.
    let note = edits.then(|| ui::guarded_form(&href(case, "notas"), note_fields()));
    Ok(Page::new(summary.title.as_str(), Section::Cases)
        .crumb("/cases", "Casos")
        .lead(folder.description.clone().unwrap_or_default())
        .body(html! {
            div.split {
                div.stack { (notes(&names, &folder, "", note)) }
                aside.stack {
                    section {
                        h2 { "La carpeta" }
                        (ui::facts_lines([
                            ("Estado", html! { (summary.status.label()) }),
                            ("La abrió", html! { (names.of(&folder.created_by)) }),
                            ("Desde", html! { (time::date(folder.created_at.local_date())) }),
                        ]))
                        @if edits {
                            (ui::button_dialog("estado", "Cambiar carpeta", "small"))
                            (status_dialog(&folder))
                        }
                    }
                    @if !folder.subjects.is_empty() {
                        section { h2 { "De qué trata" } ul { @for subject in &folder.subjects { li { (subject.label) } } } }
                    }
                    section {
                        h2 { "Para decidir" }
                        p { "Esta carpeta solo guarda notas. Una decisión con evidencia empieza desde una empresa, una compra o un mercado." }
                        @if caller.can("case:create") { (ui::btn("/cases/nuevo", "Abrir un caso")) }
                    }
                }
            }
        }))
}

/// The next thing to do, in plain words.
fn missing(sheet: &Sheet, cases: &Cases, ready: &Readiness) -> Html {
    let work = &sheet.work;
    let decision = &work.content.decision;
    if decision.lapsed(time::today()) {
        return ui::note(
            Tone::Warn,
            "La decisión venció",
            html! { "Aprobar de nuevo necesita evidencia vigente. " a href=(sheet.href("decision")) { "Ir a la decisión" } },
        );
    }
    let list: Vec<(String, String)> = match work.kind {
        Kind::Relationship => ready
            .approval_gaps
            .iter()
            .map(|code| words::gap(cases, work, code))
            .map(|(text, tab)| {
                (text, if tab.is_empty() { "#alcance".into() } else { sheet.href(tab) })
            })
            .collect(),
        Kind::Shortlist => ready
            .quotes
            .iter()
            .flat_map(|quotes| &quotes.reasons)
            .map(|code| (words::quotes(code).to_owned(), sheet.href("shortlist")))
            .collect(),
        Kind::Opportunity => opportunity(sheet, work),
        Kind::Market => Vec::new(),
    };
    let mut seen = Vec::new();
    for item in list {
        if !seen.contains(&item) {
            seen.push(item);
        }
    }
    html! {
        section {
            h2 { "Lo que sigue" }
            @if seen.is_empty() && decision.disposition == Disposition::Pending {
                p { "No falta nada para decidir. " a href=(sheet.href("decision")) { "Registrar la decisión" } }
            } @else if seen.is_empty() {
                p {
                    "Decisión: " strong { (decision.disposition.label().to_lowercase()) }
                    @if let Some(day) = decision.expires_on.filter(|_| decision.disposition.approval()) { ", hasta el " (time::date(day)) }
                    ". " a href=(sheet.href("decision")) { "Ver la decisión" }
                }
            } @else {
                ul.items { @for (text, target) in &seen { li { div { a href=(target) { (text) } } } } }
            }
        }
    }
}

fn opportunity(sheet: &Sheet, work: &Revision) -> Vec<(String, String)> {
    let Some(deal) = &work.content.qualification else { return Vec::new() };
    let target = sheet.href("opportunity");
    let mut list = Vec::new();
    if !deal.next_action.is_empty() {
        let day = deal.due_date.map(|day| format!(", {}", time::due(day, time::today())));
        list.push((format!("{}{}", deal.next_action, day.unwrap_or_default()), target.clone()));
    }
    if work.content.commercial_assessments.is_empty() {
        list.push(("Cita qué parte de la compra cumple lo que ofreces".into(), target.clone()));
    }
    if deal.status.active() && deal.next_action.is_empty() {
        list.push(("Decide si vale la pena seguir y cuál es el próximo paso".into(), target));
    }
    list
}

fn scope(desk: &Desk, edits: bool) -> Html {
    let content = &desk.work.content;
    let scope = &content.scope;
    let or = |text: &str, empty: &str| {
        let shown = if text.is_empty() { empty } else { text }.to_owned();
        html! { @if text.is_empty() { span.muted { (shown) } } @else { (shown) } }
    };
    let mut rows = vec![
        ("Pregunta", html! { (scope.question) }),
        ("Dónde", html! { (scope.geography) }),
        ("Se trata de", html! { (scope.offering_kind.label()) }),
        ("Fecha del análisis", html! { (time::date(scope.as_of)) }),
    ];
    if desk.work.kind == Kind::Relationship {
        rows.push(("Relación", or(&scope.relationship, "Sin definir")));
        rows.push(("Actividad", or(&scope.activity, "Sin definir")));
        rows.push(("Política", or(&scope.policy_name, "Sin política aplicada")));
    }
    if !scope.specification.is_empty() || desk.work.kind != Kind::Market {
        rows.push(("Especificación", or(&scope.specification, "Sin especificación")));
    }
    if !content.tags.is_empty() {
        let tags: Vec<&str> = content.tags.iter().map(|tag| &**tag).collect();
        rows.push(("Etiquetas", html! { (tags.join(", ")) }));
    }
    html! {
        section id="alcance" {
            h2 { "Alcance" }
            (ui::facts_lines(rows))
            @if edits {
                (ui::button_dialog("editar-alcance", "Editar el alcance", "small"))
                (ui::dialog("editar-alcance", "Editar el alcance", desk.long_form("alcance", "El alcance", html! {
                    p.muted { "Si cambias el alcance, las revisiones y la decisión vuelven a quedar pendientes." }
                    (ui::textarea("question", "Pregunta").value(&scope.question).max(1000))
                    (ui::text("geography", "Dónde").value(&scope.geography).max(300))
                    (ui::date("as_of", "Fecha del análisis").value(scope.as_of))
                    (ui::radios("offering", "Se trata de", &options!(Offering), scope.offering_kind.as_str()))
                    @if desk.work.kind == Kind::Relationship {
                        (ui::text("relationship", "Qué relación tendrán").value(&scope.relationship).max(300).optional())
                        (ui::text("activity", "Para qué actividad").value(&scope.activity).max(300).optional())
                    }
                    (ui::textarea("specification", "Especificación").value(&scope.specification).max(5000).optional())
                    (ui::text("tags", "Etiquetas").value(content.tags.iter().map(|t| t.to_string()).collect::<Vec<_>>().join(", ")).optional()
                        .hint("Separadas por comas."))
                    (ui::submit("Guardar alcance"))
                })))
            }
        }
    }
}

fn note_fields() -> Html {
    html! {
        (ui::textarea("body", "Agregar una nota").max(50_000).placeholder("Lo que averiguaste, con quién hablaste, qué quedó pendiente"))
        (ui::submit("Guardar nota"))
    }
}

/// `first` is the note some old cases kept in their own content.
fn notes(names: &Names, folder: &Folder, first: &str, write: Option<Html>) -> Html {
    html! {
        section id="notas" {
            h2 { "Notas" }
            @if let Some(form) = write { (form) }
            @if !first.is_empty() { p { (first) } }
            @if folder.recent_notes.is_empty() {
                p.muted { "Nadie ha escrito notas en este caso." }
            } @else {
                (ui::history(&folder.recent_notes.iter().map(|note| {
                    (note.created_at, html! { strong { (names.of(&note.author_id)) } }, Some(html! {
                        @for line in note.body.lines().filter(|line| !line.trim().is_empty()) { p { (line) } }
                    }))
                }).collect::<Vec<(At, Html, Option<Html>)>>()))
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rescope {
    revision: i64,
    question: Text,
    geography: Str<1, 300>,
    as_of: NaiveDate,
    offering: Offering,
    #[serde(default)]
    relationship: Str<0, 300>,
    #[serde(default)]
    activity: Str<0, 300>,
    #[serde(default)]
    specification: Str<0, 5000>,
    #[serde(default)]
    tags: Str<0, 1700>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewNote {
    body: Str<1, 50000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct HandOver {
    revision: i64,
    owner: Identifier,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FolderStatus {
    status: CaseStatus,
}
unchecked!(Rescope, NewNote, HandOver, FolderStatus);

async fn rescope(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Rescope>,
) -> Out<Response> {
    let mut tags: Vec<Str<1, 80>> = Vec::new();
    for tag in form.tags.split(',').map(str::trim).filter(|tag| !tag.is_empty()) {
        let tag = Str::clip(tag);
        if !tags.contains(&tag) {
            tags.push(tag);
        }
    }
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let scope = &mut content.scope;
            scope.question = form.question;
            scope.geography = form.geography;
            scope.as_of = form.as_of;
            scope.offering_kind = form.offering;
            scope.relationship = form.relationship;
            scope.activity = form.activity;
            scope.specification = form.specification;
            content.tags = List::new(tags).map_err(crate::full("etiquetas"))?;
            Ok(())
        })
    })?;
    Ok(back(&case, "", "Alcance guardado"))
}

async fn note(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<NewNote>,
) -> Out<Response> {
    let note = AddNote { body: form.body, evidence: Vec::new() };
    caller.write(|tx| folder::add_note(tx, &case, &note, &key, None))?;
    Ok(back(&case, "#notas", "Nota guardada"))
}

async fn hand_over(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<HandOver>,
) -> Out<Response> {
    caller.write(|tx| {
        tx.member(&form.owner)?;
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            content.owner = form.owner;
            Ok(())
        })
    })?;
    Ok(back(&case, "", "Responsable cambiado"))
}

async fn status(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<FolderStatus>,
) -> Out<Response> {
    caller.write(|tx| {
        tx.once(&key, &format!("case.status:{case}"), &form.status, || {
            folder::set_status(tx, &case, form.status)
        })
    })?;
    Ok(back(&case, "", "Carpeta actualizada"))
}
