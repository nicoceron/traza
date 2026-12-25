//! Removing the files of reports: which cases may let them go, what goes and what stays, and
//! the receipt of what went.

mod case;
mod proof;

use chrono::TimeDelta;
use serde::Deserialize;
use traza_kit::{At, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{self, Item, Mark, Section, Tab},
};

use crate::retention::{self, Amount, Blocker, Member, Shelf, Standing};

const ROOT: &str = "/lifecycle/informes";

pub(super) fn routes() -> Routes {
    Routes::new().page(ROOT, list).merge(case::routes()).merge(proof::routes())
}

fn tabs() -> Html {
    ui::tabs(
        "Qué se conserva",
        &[
            Tab::new("/lifecycle", "Casos"),
            Tab::new("/lifecycle/documentos", "Documentos"),
            Tab::new(ROOT, "Informes"),
        ],
    )
}

/// Address of the reports of a case for whoever decides how long they stay.
pub(super) fn href(case: &str, part: &str) -> String {
    let slash = if part.is_empty() { "" } else { "/" };
    format!("{ROOT}/{case}{slash}{part}")
}

/// Last day, in Colombia, that something kept until `at` is still kept.
fn last_day(at: At) -> String {
    time::date((at - TimeDelta::seconds(1)).local_date())
}

/// The page of one case, or of something about it.
fn page(title: &str, case: &str, name: Option<&str>) -> Page {
    let page = Page::new(title, Section::Settings)
        .crumb("/lifecycle", "Conservación")
        .crumb(ROOT, "Informes");
    match name {
        Some(name) => page.crumb(href(case, ""), name),
        None => page,
    }
}

/// `Informe de la versión 14`, or what a copy is called.
fn name(copy: bool, revision: i64) -> String {
    let kind = if copy { "Copia con partes cubiertas" } else { "Informe" };
    format!("{kind} de la versión {revision}")
}

/// What a removal took, in words.
fn taken(family: &[Member]) -> String {
    let copies = family.iter().filter(|one| one.parent_report_id.is_some()).count();
    let revision = family.first().map_or(0, |one| one.case_revision);
    match copies {
        n if n == family.len() => name(true, revision),
        0 => name(false, revision),
        n => format!("{} y {}", name(false, revision), fmt::count(n as i64, "copia", "copias")),
    }
}

/// `3 informes y 1 copia`.
pub(super) fn amount(of: Amount) -> String {
    let reports = fmt::count(of.reports, "informe", "informes");
    let copies = fmt::count(of.copies, "copia", "copias");
    match (of.reports, of.copies) {
        (_, 0) => reports,
        (0, _) => copies,
        _ => format!("{reports} y {copies}"),
    }
}

/// What a removal never reaches, said the same way before and after it.
fn stays() -> Html {
    html! {
        section {
            h2 { "Qué queda" }
            ul {
                li { "El caso con sus versiones, su evidencia y sus decisiones." }
                li { "Que cada informe existió, quién lo emitió y quién lo borró, cuándo y por qué." }
                li { "Las copias de seguridad anteriores, hasta que se reemplacen." }
                li { "Los archivos que alguien haya descargado." }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filters {
    #[serde(default)]
    q: Str<0, 120>,
    estado: Option<Standing>,
    cursor: Option<String>,
}
unchecked!(Filters);

async fn list(caller: Caller, Query(filters): Query<Filters>) -> Out<Page> {
    let (counts, shown, page) = caller.read(|tx| {
        let counts = retention::counts(tx, &filters.q)?;
        // Without a choice, the page opens on what needs someone.
        let first = if counts[0] > 0 { Standing::Due } else { Standing::Kept };
        let shown = filters.estado.unwrap_or(first);
        let cursor = filters.cursor.as_deref();
        Ok((counts, shown, retention::shelves(tx, &filters.q, shown, cursor, 25)?))
    })?;
    let chips: Vec<_> = Standing::ALL
        .iter()
        .zip(counts)
        .map(|(state, n)| (Some(state.as_str()), format!("{} ({})", state.label(), fmt::int(n))))
        .collect();
    let nothing = match shown {
        Standing::Due => "Ningún caso cumple todavía las condiciones para borrar sus informes.",
        Standing::Kept => "Ningún caso tiene informes por conservar.",
        Standing::Gone => "Nadie ha borrado informes.",
    };
    Ok(Page::new("Informes que se conservan", Section::Settings)
        .crumb("/lifecycle", "Conservación")
        .lead("Hasta cuándo se guardan los informes de cada caso, cuáles ya puedes borrar y qué se borró.")
        .body(html! {
            (tabs())
            (ui::swap_form(ROOT, "#informes", html! {
                @if let Some(state) = filters.estado { (ui::hidden("estado", state)) }
                div.filters { (ui::search("q", "Buscar por el título del caso").value(&filters.q)) }
            }))
            div id="informes" .stack {
                @if counts == [0; 3] && filters.q.is_empty() {
                    (ui::empty("Todavía no hay informes", "Cuando alguien emita uno desde un caso, aquí verás hasta cuándo se guarda.", ui::btn("/cases", "Ir a los casos")))
                } @else {
                    (ui::chips("estado", Some(shown.as_str()), &chips))
                    @if page.items.is_empty() {
                        p.muted { @if filters.q.is_empty() { (nothing) } @else { "Ningún caso de este grupo tiene «" (filters.q) "» en el título." } }
                    } @else {
                        h2.sr { (fmt::count(page.items.len() as i64, "caso", "casos")) }
                        (ui::items(page.items.iter().map(|shelf| entry(shelf, shown))))
                    }
                    (ui::pager(page.next_cursor.as_deref()))
                }
            }
            section {
                h2 { "Cuándo se pueden borrar" }
                ul {
                    li { "El caso está restringido, así que nadie sigue trabajando en él." }
                    li { "Ya pasó la fecha hasta la que se decidió conservarlo." }
                    li { "No hay una orden de conservarlo." }
                }
                p.muted { "Las tres cosas se cambian en " a href="/lifecycle" { "Casos" } "." }
            }
        }))
}

fn entry(shelf: &Shelf, shown: Standing) -> Item {
    let mut item = Item::new(href(&shelf.case_id, ""), shelf.title.as_str());
    if shelf.kept.total() > 0 {
        item = item.meta(format!("Guarda {}", amount(shelf.kept)));
    }
    if shelf.gone.total() > 0 {
        let went = if shelf.gone.total() == 1 { "Se borró" } else { "Se borraron" };
        item = item.meta(format!("{went} {}", amount(shelf.gone)));
    }
    match shown {
        Standing::Gone => item,
        Standing::Due => {
            let until = shelf.until.map(last_day).unwrap_or_default();
            item.body(format!("Se conservaba hasta el {until}."))
                .aside(ui::mark(Mark::Due, "Se puede borrar"))
        }
        Standing::Kept => item.body(held(&shelf.blockers, shelf.until)),
    }
}

/// Everything that keeps the reports of a case, as one sentence.
fn held(blockers: &[Blocker], until: Option<At>) -> String {
    let told: Vec<String> = blockers
        .iter()
        .map(|blocker| match blocker {
            Blocker::Open => "el caso sigue abierto".into(),
            Blocker::Undated => "no tiene fecha hasta la que se conserva".into(),
            Blocker::NotDue => {
                format!("se conserva hasta el {}", until.map(last_day).unwrap_or_default())
            }
            Blocker::Held => "hay una orden de conservarlo".into(),
        })
        .collect();
    let (last, rest) =
        told.split_last().map_or((String::new(), &[][..]), |(last, rest)| (last.clone(), rest));
    let text = if rest.is_empty() { last } else { format!("{} y {last}", rest.join(", ")) };
    let mut letters = text.chars();
    let first = letters.next().into_iter().flat_map(char::to_uppercase);
    first.chain(letters).chain(['.']).collect()
}
