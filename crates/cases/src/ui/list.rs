//! Every case of the workspace, with filters that stay in the address.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_db::{Names, Person};
use traza_kit::{At, Error, Identifier, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Req, Response, Routes,
    axum::response::IntoResponse as _,
    html, on_paper, options, redirect,
    ui::{self, Cell, Choice, Column, Mark, Section, Tone},
};

use super::{
    assign::{others, selectable, tick},
    people, words,
};
use crate::{
    Cases, drafts,
    folder::CaseStatus,
    library::{self, Checks, Due, LibraryFilters, LibraryItem, LibraryPage, Order, Shelf, State},
    offboard,
    queue::Freshness,
};

const EACH: usize = 25;

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases", cases)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    q: Str<0, 120>,
    tipo: Option<Shelf>,
    /// Who is in charge.
    de: Option<Identifier>,
    estado: Option<State>,
    proxima: Option<Due>,
    evidencia: Option<Freshness>,
    revisiones: Option<Checks>,
    /// Who has an open task.
    tareas: Option<Identifier>,
    decidio: Option<Identifier>,
    desde: Option<NaiveDate>,
    hasta: Option<NaiveDate>,
    orden: Option<Order>,
    cursor: Option<String>,
    /// Links of the previous application open a case this way.
    case: Option<String>,
}
unchecked!(Asked);

async fn cases(caller: Caller, Query(asked): Query<Asked>) -> Out<Response> {
    if let Some(case) = asked.case.and_then(|case| Identifier::new(case).ok()) {
        return Ok(redirect(super::href(&case, "")));
    }
    if caller.read(offboard::closed)? {
        return Ok(closed(&caller).into_response());
    }
    let defaults = LibraryFilters::default();
    let filters = LibraryFilters {
        query: asked.q,
        kind: asked.tipo,
        owner: asked.de,
        assignee: asked.tareas,
        reviewer: asked.decidio,
        checks: asked.revisiones,
        state: asked.estado,
        freshness: asked.evidencia.unwrap_or(defaults.freshness),
        due: asked.proxima,
        updated_from: asked.desde,
        updated_to: asked.hasta,
        order: asked.orden.unwrap_or(defaults.order),
    };
    let cursor = asked.cursor.as_deref();
    let (found, owners, names, team, left) = caller.read(|tx| {
        let found = match library::list(tx, caller.get::<Cases>(), &filters, cursor, EACH) {
            Err(error) if solvable(&error) => Err(error),
            found => Ok(found?),
        };
        let left = everything(&filters) && cursor.is_none() && drafts::waiting(tx)?;
        Ok((found, library::owners(tx)?, tx.names()?, tx.people()?, left))
    })?;
    let shelf = Shelves { caller: &caller, filters, names, team, owners };
    Ok(Page::new("Casos", Section::Cases)
        .lead("Cada caso guarda una pregunta, su evidencia y la decisión que tomaste con ella.")
        .actions(html! {
            @if caller.can("case:create") { (ui::main_btn("/cases/nuevo", "Abrir un caso")) }
            (ui::menu("Más", html! {
                a href="/drafts" { "Textos sin guardar" }
                a href="/identity" { "Identidad de empresas" }
                a href="/policies" { "Políticas de verificación" }
                @if caller.can("case:lifecycle") { a href="/lifecycle" { "Conservación" } }
            }))
        })
        .body(html! {
            @if left && !on_paper() {
                (ui::note(Tone::Info, "", html! {
                    "Dejaste algo a medio escribir. " a href="/drafts" { "Ver tus textos sin guardar" }
                }))
            }
            (shelf.form())
            (shelf.region(&found, cursor.is_some()))
        })
        .into_response())
}

/// A closed workspace hides its cases. Saying so avoids looking for them.
pub(super) fn closed(caller: &Caller) -> Page {
    let manages = caller.can("membership:manage");
    Page::new("Casos", Section::Cases).body(ui::empty(
        "Este espacio está cerrado",
        "Los casos siguen guardados, pero nadie puede abrirlos.",
        if manages {
            ui::btn("/lifecycle/cerrar", "Ver cómo abrirlo de nuevo")
        } else {
            html! {}
        },
    ))
}

/// What a person can put right without leaving the list is said in its place. A link to a later
/// page only works for a while, and only for whoever opened it.
fn solvable(error: &Error) -> bool {
    let code = error.code();
    code.contains("CURSOR")
        || ["CASE_LIBRARY_QUERY_INVALID", "REVIEW_QUEUE_INDEX_PENDING"].contains(&code)
}

/// Whether nothing narrows the list. Its order does not count.
fn everything(filters: &LibraryFilters) -> bool {
    *filters == LibraryFilters { order: filters.order, ..LibraryFilters::default() }
}

/// A filter, unless it has the value everyone gets.
fn usual<T: PartialEq>(value: T, default: T) -> Option<T> {
    (value != default).then_some(value)
}

/// A state with the thing it speaks about, for a list that mixes all of them.
fn named(state: State) -> String {
    let of = match state {
        State::Decision(_) => "Decisión",
        State::Deal(_) => "Oportunidad",
        State::Quotes(_) => "Selección",
        State::Folder(_) => "Caso",
    };
    format!("{of}, {}", state.label().to_lowercase())
}

/// What the list draws with.
struct Shelves<'a> {
    caller: &'a Caller,
    filters: LibraryFilters,
    names: Names,
    team: Vec<Person>,
    /// Who is in charge of some case, even if they left the team.
    owners: Vec<String>,
}

impl Shelves<'_> {
    fn form(&self) -> Html {
        let filters = &self.filters;
        let states = State::all().map(|state| Choice::new(state.code(), named(state))).collect();
        let everyone = self.everyone();
        let whom = |name: &str, label: &str, person: &Option<Identifier>| {
            let field = ui::select(name, label, everyone.clone()).optional();
            field.placeholder("Cualquiera").maybe(person.as_deref())
        };
        let day = |name: &str, label: &str, day: Option<NaiveDate>| {
            let years = (Some("2000-01-01"), Some("2100-12-31"));
            ui::date(name, label).optional().between(years.0, years.1).maybe(day)
        };
        // What everyone gets without asking stays out of the address.
        let (mut orders, mut evidence) = (options!(Order), options!(Freshness));
        orders.retain(|choice| choice.value != Order::Recent.as_str());
        evidence.retain(|choice| choice.value != Freshness::All.as_str());
        let main = LibraryFilters {
            query: filters.query.clone(),
            kind: filters.kind,
            owner: filters.owner.clone(),
            state: filters.state,
            due: filters.due,
            ..LibraryFilters::default()
        };
        ui::swap_form(
            "/cases",
            "#casos",
            html! {
                div.filters.pairs {
                    (ui::search("q", "Buscar").value(&filters.query).max(120).placeholder("Título, empresa o NIT"))
                    (ui::select("tipo", "Tipo de caso", options!(Shelf)).optional().placeholder("Todos").maybe(filters.kind))
                    (whom("de", "A cargo de", &filters.owner))
                    (ui::select("estado", "Estado", states).optional().placeholder("Cualquiera").maybe(filters.state.map(State::code)))
                    (ui::select("proxima", "Próxima revisión", options!(Due)).optional().placeholder("Cualquier fecha").maybe(filters.due))
                }
                details.more open[main != *filters] {
                    summary { "Más filtros" }
                    div.filters.pairs {
                        (ui::select("orden", "Orden", orders).optional().placeholder(Order::Recent.label()).maybe(usual(filters.order, Order::Recent)))
                        (ui::select("evidencia", "Evidencia", evidence).optional().placeholder("Cualquiera").maybe(usual(filters.freshness, Freshness::All)))
                        (ui::select("revisiones", "Verificaciones", options!(Checks)).optional().placeholder("Cualquiera").maybe(filters.checks))
                        (whom("tareas", "Con tareas de", &filters.assignee))
                        (whom("decidio", "Decidido por", &filters.reviewer))
                        (day("desde", "Cambió desde", filters.updated_from))
                        (day("hasta", "Cambió hasta", filters.updated_to))
                    }
                }
            },
        )
    }

    /// The team, whoever left it and still has cases, and whoever the address asks about.
    fn everyone(&self) -> Vec<Choice> {
        let mut everyone = people(&self.team, |_| true);
        let LibraryFilters { owner, assignee, reviewer, .. } = &self.filters;
        let asked = [owner, assignee, reviewer].into_iter().flatten().map(ToString::to_string);
        for id in self.owners.iter().cloned().chain(asked) {
            if everyone.iter().all(|choice| choice.value != id) {
                let name = format!("{}, ya no está en el equipo", self.names.of(&id));
                everyone.push(Choice::new(id, name));
            }
        }
        everyone
    }

    fn region(&self, found: &Result<LibraryPage, Error>, paged: bool) -> Html {
        let waiting = found.as_ref().is_err_and(|error| error.is("REVIEW_QUEUE_INDEX_PENDING"));
        let start = Req::current().map(|req| req.with_param("cursor", None)).unwrap_or_default();
        html! {
            div id="casos" .stack data-poll=[waiting.then_some("2000")] {
                (self.shortcuts())
                @match found {
                    Err(_) if waiting => {
                        (ui::note(Tone::Info, "", "Traza está preparando la lista completa. Aparecerá aquí sola en unos segundos."))
                    }
                    Err(error) => {
                        (ui::note(Tone::Warn, "", html! {
                            (error.message()) " "
                            @if error.code().contains("CURSOR") { a href=(start) { "Volver al inicio de la lista" } }
                            @else { a href="/cases" { "Quitar los filtros" } }
                        }))
                    }
                    Ok(page) if page.items.is_empty() => (self.nothing(page.as_of)),
                    Ok(page) => (self.rows(page, paged)),
                }
            }
        }
    }

    /// The lists people open every day.
    fn shortcuts(&self) -> Html {
        let me = Identifier::new(&self.caller.viewer.principal).ok();
        let order = self.filters.order;
        let all = || LibraryFilters { order, ..LibraryFilters::default() };
        let mine = me.as_deref().unwrap_or_default();
        let lists = [
            ("/cases".into(), "Todos", all()),
            (
                format!("/cases?de={mine}"),
                "A mi cargo",
                LibraryFilters { owner: me.clone(), ..all() },
            ),
            (
                format!("/cases?tareas={mine}"),
                "Con tareas mías",
                LibraryFilters { assignee: me.clone(), ..all() },
            ),
            (
                "/cases?proxima=semana".into(),
                "Vencidos y por vencer",
                LibraryFilters { due: Some(Due::Week), ..all() },
            ),
            (
                "/cases?evidencia=missing".into(),
                "Falta evidencia",
                LibraryFilters { freshness: Freshness::Missing, ..all() },
            ),
            (
                "/cases?tipo=case".into(),
                "Sin análisis",
                LibraryFilters { kind: Some(Shelf::Case), ..all() },
            ),
        ];
        html! {
            nav aria-label="Listas frecuentes" {
                ul.chips { @for (href, label, list) in lists {
                    li { a.chip href=(href) aria-current=[(list == self.filters).then_some("true")] { (label) } }
                } }
            }
        }
    }

    /// An empty list says what was looked for and when.
    fn nothing(&self, as_of: At) -> Html {
        if everything(&self.filters) {
            let opens = self.caller.can("case:create");
            return ui::empty(
                "Abre tu primer caso",
                "Un caso guarda una pregunta, la evidencia que encontraste y la decisión que tomaste con ella.",
                html! { @if opens { (ui::main_btn("/cases/nuevo", "Abrir un caso")) } },
            );
        }
        let looked = html! {
            "Traza buscó entre los casos que puedes abrir el " (time::moment(as_of)) ". Prueba con otra palabra o quita algún filtro."
        };
        ui::empty("Ningún caso coincide", looked, ui::btn("/cases", "Ver todos los casos"))
    }

    fn rows(&self, page: &LibraryPage, paged: bool) -> Html {
        let hands = self.caller.can("case:write") && others(&self.team);
        let first = match self.filters.order {
            Order::Recent => "primero lo último que cambió",
            Order::Next => "primero lo que vence antes",
        };
        let total = fmt::count(page.total, "caso", "casos");
        let table = ui::table([
            Column::new("Caso"),
            Column::new("Estado"),
            Column::new("A cargo de"),
            Column::new("Próxima revisión").sort(Order::Next.as_str()),
            Column::new("Evidencia"),
            Column::fit("Actualizado").sort(Order::Recent.as_str()),
        ])
        .caption(format!("{total}, {first}"))
        .rows(page.items.iter().map(|item| self.row(item, hands)));
        let list = html! { (table) };
        html! {
            @if paged && !on_paper() {
                p.muted { "Así estaba la lista el " (time::moment(page.as_of)) ". Vuelve al inicio para ver lo que cambió después." }
            }
            @if hands && page.items.iter().any(|item| item.revision.is_some()) { (selectable(list, &self.team)) }
            @else { (list) }
            (ui::pager(page.next_cursor.as_deref()))
        }
    }

    fn row(&self, item: &LibraryItem, hands: bool) -> Vec<Cell> {
        let more = item.subject_count - item.subjects.len() as i64;
        let title = html! {
            a href=(super::href(&item.case_id, "")) { (item.title) }
            @if !item.subjects.is_empty() {
                small { (item.subjects.join(", ")) @if more > 0 { " y " (more) " más" } }
            }
        };
        let version = item.revision.zip(item.work_sha256.as_deref());
        let closed = item.folder != CaseStatus::Open && item.revision.is_some();
        vec![
            ui::cell(html! {
                @if hands {
                    div.option {
                        @match version {
                            Some((revision, sha256)) => (tick(&item.case_id, revision, sha256, &item.title)),
                            None => span.gap {},
                        }
                        div { (title) }
                    }
                } @else { (title) }
            }),
            ui::cell(html! {
                (words::state(item.state))
                small { (item.kind.label()) @if closed { ", caso " (item.folder.label().to_lowercase()) } }
            }),
            ui::cell(html! {
                @match &item.owner {
                    Some(owner) => (self.names.of(owner)),
                    None => span.muted { "Nadie todavía" },
                }
                @match (item.open_tasks, item.assigned_to_me && !on_paper()) {
                    (0, _) => {},
                    (1, true) => small { "1 tarea tuya" },
                    (count, mine) => small {
                        (fmt::count(count, "tarea abierta", "tareas abiertas"))
                        @if mine { ", alguna tuya" }
                    },
                }
            }),
            ui::cell(match item.next {
                Some((day, what)) => html! { (words::deadline(day)) small { (what.label()) } },
                None => html! { span.muted { "Sin fecha" } },
            }),
            ui::cell(evidence(item)),
            ui::cell(html! {
                span title=(time::moment(item.updated_at)) { (time::relative(item.updated_at, At::now())) }
            }),
        ]
    }
}

/// What a case still needs from its evidence. Nothing required is not the same as complete.
fn evidence(item: &LibraryItem) -> Html {
    if item.revision.is_none() {
        return html! { span.muted { "Sin análisis" } };
    }
    let short = item.missing_required + item.stale_required;
    html! {
        (words::waits(item.missing_required, item.stale_required, item.candidate_findings))
        @if item.required == 0 { span.muted { "Ninguna obligatoria" } }
        @else if short == 0 { (ui::mark(Mark::Full, "Lo obligatorio está vigente")) }
        @if item.unreviewed_checks > 0 {
            small { (fmt::count(item.unreviewed_checks, "verificación sin revisar", "verificaciones sin revisar")) }
        }
    }
}
