//! Are these two records the same company? Both in view, what speaks for and against, and the
//! person who decided.

mod record;
mod sides;

use serde::Deserialize;
use traza_db::{Names, Tx};
use traza_kit::{Error, Identifier, Result, Str, fmt, nit, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes,
    axum::response::IntoResponse,
    html, options, redirect, redirect_with,
    ui::{self, Item, Mark, Section},
};

use self::sides::{Side, side_by_side, signs};
use super::{heading, href, words};
use crate::{
    Cases, directory,
    drafts::forms::{Place, Unfinished},
    identity::{self, CreateMapping, MappingView, Pointer, Reason, Status},
    named::{self, Mention},
    work::{Evidence, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/identity", list)
        .form("/identity", create)
        .page("/identity/comparar", propose)
        .merge(record::routes())
}

const TITLE: &str = "Identidad de empresas";

fn address(id: &str) -> String {
    format!("/identity/{id}")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    case_id: Option<Identifier>,
    #[serde(default)]
    q: Str<0, 120>,
    estado: Option<Status>,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Pair {
    case_id: Identifier,
    con: Identifier,
    evidencia: Identifier,
}

/// What the person saw when they wrote, so a change in between is noticed.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Proposal {
    case_id: Identifier,
    revision: i64,
    con: Identifier,
    con_revision: i64,
    evidencia: Identifier,
    purpose: Reason,
    rationale: Reason,
}

unchecked!(Asked, Pair, Proposal);

async fn list(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    if let Some(case) = &asked.case_id {
        return of_case(&caller, case, &asked.q);
    }
    let cases = caller.get::<Cases>();
    let (page, titles, names) = caller.read(|tx| {
        let page = cases.every_mapping(tx, asked.estado, asked.cursor.as_deref(), 20)?;
        let titles = titles(tx, &page.items)?;
        Ok((page, titles, tx.names()?))
    })?;
    let filtered = asked.estado.is_some() || asked.cursor.is_some();
    Ok(Page::new(TITLE, Section::Cases)
        .crumb("/cases", "Casos")
        .lead("Dos registros pueden nombrar a la misma empresa. Aquí una persona los compara y decide. Traza no une nada por su cuenta.")
        .body(html! {
            (ui::swap_form("/identity", "#comparaciones", html! {
                div.filters {
                    (ui::select("estado", "Qué se concluyó", options!(Status)).optional().placeholder("Todo").maybe(asked.estado))
                }
            }))
            div id="comparaciones" .stack {
                @if page.items.is_empty() && filtered {
                    (ui::empty("Ninguna comparación coincide", "Quita el filtro para verlas todas.", ui::btn("/identity", "Ver todas")))
                } @else if page.items.is_empty() {
                    (ui::empty(
                        "Nadie ha comparado registros todavía",
                        "Abre el caso de una contraparte y, en su evidencia, elige comparar el registro de la empresa.",
                        ui::btn("/cases?tipo=relationship", "Ver las contrapartes"),
                    ))
                } @else {
                    (heading(page.items.len(), page.next_cursor.is_some(), "comparación", "comparaciones"))
                    (ui::items(page.items.iter().zip(&titles).map(|(view, title)| {
                        row(view, &names).meta(html! { "En " (title) })
                    })))
                    (ui::pager(page.next_cursor.as_deref()))
                }
            }
        }))
}

/// Titles of the cases where each comparison started.
fn titles(tx: &Tx, views: &[MappingView]) -> Result<Vec<String>> {
    let title = |view: &MappingView| {
        let case = view.record.subject.pointer.case_id.as_str();
        let sql = "SELECT title FROM cases_case WHERE tenant_id = ? AND case_id = ?";
        Ok(tx.value(sql, (tx.tenant()?, case))?.unwrap_or_default())
    };
    views.iter().map(title).collect()
}

/// A comparison in a list: both names, what was concluded and by whom.
fn row(view: &MappingView, names: &Names) -> Item {
    let record = &view.record;
    let title = format!("{} y {}", record.subject.evidence.title(), record.source.evidence.title());
    Item::new(address(&record.mapping_id), title)
        .body(record.purpose.as_str())
        .meta(names.of(&record.updated_by))
        .meta(time::moment(record.updated_at))
        .aside(standing(view))
}

fn standing(view: &MappingView) -> Html {
    if !view.current() {
        return ui::mark(Mark::Due, "Cambió un registro");
    }
    let mark = match view.record.status {
        Status::Unresolved => Mark::Open,
        Status::Accepted => Mark::Full,
        Status::Rejected => Mark::Stop,
        Status::Disputed => Mark::Half,
    };
    ui::mark(mark, view.record.status.label())
}

fn of_case(caller: &Caller, case: &str, query: &str) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (work, mappings, others, names) = caller.read(|tx| {
        let work = cases.get(tx, case, None)?;
        let others = match identity::company(&work) {
            Some(item) => named::others(tx, item, query)?,
            None => Vec::new(),
        };
        Ok((work, cases.mappings_of(tx, case)?, others, tx.names()?))
    })?;
    let page = Page::new("¿Con qué otro registro la comparas?", Section::Cases)
        .crumb("/cases", "Casos")
        .crumb(href(case, "evidencia"), work.title.as_str());
    let Some(item) = identity::company(&work) else {
        return Ok(page.body(ui::empty(
            "Este caso no tiene una empresa para comparar",
            "Las comparaciones empiezan en el caso de una contraparte, que trata de una sola empresa.",
            ui::btn("/cases?tipo=relationship", "Ver las contrapartes"),
        )));
    };
    Ok(page
        .lead(html! { "Este caso trata de " strong { (item.title()) } ", " (words::written_nit(item)) "." })
        .body(html! {
            @if !mappings.is_empty() {
                section {
                    h2 { "Comparaciones que ya existen" }
                    (ui::items(mappings.iter().map(|view| row(view, &names))))
                }
            }
            section {
                h2 { "Registros guardados en otros casos" }
                (ui::swap_form("/identity", "#registros", html! {
                    (ui::hidden("case_id", case))
                    div.filters { (ui::search("q", "Buscar por nombre o NIT").value(query).max(120)) }
                }))
                div id="registros" .stack {
                    @if others.is_empty() {
                        (ui::empty(
                            if query.is_empty() { "Ningún otro registro se le parece" } else { "Ningún otro registro coincide" },
                            "Se busca entre las empresas de los casos que puedes abrir. Si el otro registro no está en ninguno, ábrele un caso primero.",
                            ui::btn("/suppliers", "Buscar la otra empresa"),
                        ))
                    } @else {
                        p.sr data-say { (fmt::count(others.len() as i64, "registro", "registros")) }
                        @if query.is_empty() { p.muted { "Tienen el mismo NIT o un nombre parecido." } }
                        (ui::items(others.iter().map(|other| suggestion(case, item, other))))
                    }
                }
            }
        }))
}

fn suggestion(case: &str, item: &Evidence, other: &Mention) -> Item {
    let query = format!("case_id={case}&con={}&evidencia={}", other.case, other.evidence);
    let same = other.nit.is_some() && other.nit == directory::tax_id(item);
    Item::new(format!("/identity/comparar?{query}"), &other.name)
        .meta(match (&other.nit, &other.ending) {
            (Some(nit), _) => format!("NIT {}", nit::display(nit)),
            (None, Some(ending)) => format!("NIT terminado en {ending}"),
            (None, None) => "Sin NIT publicado".into(),
        })
        .meta(html! { "En " (other.title) })
        .aside(html! { @if same { "Mismo NIT" } })
}

async fn propose(caller: Caller, Query(pair): Query<Pair>) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let (work, other, left, known) = caller.read(|tx| {
        let work = cases.get(tx, &pair.case_id, None)?;
        let other = cases.get(tx, &pair.con, None)?;
        let ids = identity::company(&work).zip(other.evidence(&pair.evidencia));
        let known = match ids {
            Some((a, b)) => {
                let (a, b) = (a.source_identity.as_str(), b.source_identity.as_str());
                let id = identity::mapping_id(tx.tenant()?, &pair.case_id, a, b);
                cases.mapping(tx, &id, None).ok().map(|_| id)
            }
            None => None,
        };
        let left = Unfinished::of(tx, Place::Case(pair.case_id.clone()))?;
        Ok((work, other, left, known))
    })?;
    if let Some(id) = known {
        return Ok(redirect(address(&id)));
    }
    let (Some(item), Some(found)) = (identity::company(&work), other.evidence(&pair.evidencia))
    else {
        return Err(gone().into());
    };
    let sides = [
        Side { label: "Este caso", case: &work.case_id, title: &work.title, item },
        Side { label: "El otro registro", case: &other.case_id, title: &other.title, item: found },
    ];
    let page = Page::new("¿Son la misma empresa?", Section::Cases)
        .crumb("/cases", "Casos")
        .crumb(href(&work.case_id, "evidencia"), work.title.as_str())
        .crumb(format!("/identity?case_id={}", work.case_id), "Comparar")
        .body(html! {
            (side_by_side("Los dos registros", &sides))
            (signs(item, found))
            section.narrow {
                h2 { "Deja la comparación para decidir" }
                @if caller.can("case:write") {
                    (proposal(&left, &work, &other, found))
                } @else {
                    p { "Para dejarla hace falta permiso para cambiar casos. Pídeselo a quien administra el espacio." }
                }
            }
        });
    Ok(page.into_response())
}

fn gone() -> Error {
    Error::missing("IDENTITY_EVIDENCE_MISMATCH", "Ese registro ya no está en el caso.")
}

fn proposal(left: &Unfinished, work: &Revision, other: &Revision, found: &Evidence) -> Html {
    let evidence = found.evidence_id.as_str();
    left.form(
        "/identity",
        &format!("identidad/{}/{evidence}", other.case_id),
        &format!("La comparación con {}", found.title()),
        None,
        html! {
            (ui::hidden("case_id", &work.case_id))
            (ui::hidden("revision", work.revision))
            (ui::hidden("con", &other.case_id))
            (ui::hidden("con_revision", other.revision))
            (ui::hidden("evidencia", evidence))
            (ui::text("purpose", "Para qué necesitas saberlo").min(3).max(2000)
                .placeholder("Antes de pagarle la primera factura"))
            (ui::textarea("rationale", "Qué viste en los registros").min(3).max(2000)
                .placeholder("El NIT es el mismo y el nombre cambió hace un año"))
            (ui::submit("Dejarla para decidir"))
            p.muted { "La decide alguien que pueda revisar identidades en tu espacio." }
        },
    )
}

/// The exact evidence of a version the person had on screen.
fn pointer(work: &Revision, id: &str) -> Result<Pointer> {
    work.evidence(id).map(|item| Pointer::to(work, item)).ok_or_else(gone)
}

async fn create(caller: Caller, Form(key, form): Form<Proposal>) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let record = caller.write(|tx| {
        let work = cases.get(tx, &form.case_id, Some(form.revision))?;
        let other = cases.get(tx, &form.con, Some(form.con_revision))?;
        let company = identity::company(&work).ok_or_else(gone)?;
        let body = CreateMapping {
            subject: Pointer::to(&work, company),
            source: pointer(&other, &form.evidencia)?,
            purpose: form.purpose,
            rationale: form.rationale,
        };
        cases.create_mapping(tx, &body, &key)
    })?;
    Ok(redirect_with(address(&record.mapping_id), "Comparación guardada"))
}
