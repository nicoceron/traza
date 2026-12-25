//! Companies found by name, by tax number or by the activity they registered.

use std::collections::BTreeSet;

use traza_kit::{Error, fmt, nit, text::words, time};
use traza_web::{
    Html, Req, html,
    ui::{self, Cell, Choice, Column, Line, Tone, cell},
};

use super::choose::Choosing;
use crate::{
    companies::{
        Answer, Asked, Company, Directory, directory::why_left_out, name_of, place_of, precedence,
        search::Match, trade::Trade,
    },
    names::Rank,
    places::town,
    ui::{
        files,
        parts::{inside, notice, page_of, unread_all},
    },
};

/// Descriptions of one company, with the best reason it is in the answer.
struct Found<'a> {
    rank: &'a Rank,
    /// The one that names it today goes first.
    companies: Vec<&'a Company>,
}

impl<'a> Found<'a> {
    fn name(&self) -> &'a str {
        name_of(self.companies.iter().copied()).unwrap_or_default()
    }
}

/// Joins the descriptions that carry the same number. Companies with the same name and
/// different numbers stay apart.
fn by_number(matches: &[Match]) -> Vec<Found<'_>> {
    let mut found: Vec<Found> = Vec::new();
    for item in matches {
        match found.iter_mut().find(|known| known.companies[0].nit == item.company.nit) {
            Some(known) => known.companies.push(&item.company),
            None => found.push(Found { rank: &item.rank, companies: vec![&item.company] }),
        }
    }
    for item in &mut found {
        item.companies.sort_by_cached_key(|company| precedence(company));
    }
    found
}

/// The name of each company and the description that names it today.
pub fn once_each(answer: &Answer) -> Vec<(&str, &Company)> {
    let found = by_number(&answer.matches).into_iter();
    found.map(|found| (found.name(), found.companies[0])).collect()
}

/// Different companies in an answer.
pub fn count(answer: &Answer) -> usize {
    by_number(&answer.matches).len()
}

pub fn summary(answer: &Answer) -> Html {
    let found = by_number(&answer.matches);
    let read = match answer.failures().next() {
        None => "los directorios públicos que lee Traza",
        Some(_) => "los directorios públicos que se pudieron leer",
    };
    html! {
        @match (&answer.asked, &found[..]) {
            (Asked::Nit(nit), [one, ..]) => {
                "El NIT " (nit::display(nit)) " es de " strong { (one.name()) } "."
            }
            (Asked::Nit(nit), []) => {
                "El NIT " (nit::display(nit)) " no aparece en " (read) "."
            }
            (Asked::Name(_), []) => { "Ninguna empresa se llama así en " (read) "." }
            (Asked::Name(_), found) => {
                (fmt::count(found.len() as u64, "empresa tiene", "empresas tienen"))
                " ese nombre o uno que lo contiene. Confirma el NIT antes de elegir."
            }
        }
    }
}

pub fn list(answer: &Answer, page: Option<usize>, choosing: &Choosing) -> Html {
    let found = by_number(&answer.matches);
    let near = by_number(&answer.suggestions);
    let (shown, page, pages) = page_of(&found, page);
    let missing: Vec<(&str, &Error)> =
        answer.failures().map(|(directory, error)| (directory.spoken(), error)).collect();
    html! {
        (unread_all(&missing))
        @if answer.cut {
            (notice(Tone::Warn, "Hay más nombres de los que se miraron", "Traza revisó los primeros de cada directorio. Escribe el nombre completo o el NIT para no dejar ninguno por fuera."))
        }
        @if !found.is_empty() {
            (table(shown, choosing))
            (files::under(found.len(), page, pages))
        } @else if !near.is_empty() {
            (notice(Tone::Info, "Quizá escribiste otra letra", "Nadie se llama así. Estos nombres cambian en una sola letra."))
            (table(&near, choosing))
        } @else if missing.len() < answer.readings.len() {
            (ui::empty(
                if missing.is_empty() { "No aparece en los directorios" } else { "No aparece en los directorios que se pudieron leer" },
                "Traza busca sociedades registradas en cámaras de comercio, proveedores del Estado y las empresas más grandes. Las fundaciones, las cooperativas y las personas se registran de otra forma, así que pueden existir y no aparecer aquí.",
                html! { (ui::small_btn("/screening", "Buscar el nombre en listas oficiales")) },
            ))
        }
        (left_out(answer))
    }
}

fn table(found: &[Found], choosing: &Choosing) -> Html {
    let mut columns = vec![
        Column::new("Empresa"),
        Column::new("Dónde está"),
        Column::new("Estado"),
        Column::new("Por qué aparece"),
    ];
    if choosing.verifies() {
        columns.push(Column::fit(""));
    }
    html! { (ui::table(columns).label("Empresas encontradas").rows(found.iter().map(|item| row(item, choosing)))) }
}

fn row(found: &Found, choosing: &Choosing) -> Vec<Cell> {
    let main = found.companies[0];
    let mut others: Vec<&str> = Vec::new();
    for company in &found.companies {
        for name in std::iter::once(&company.name).chain(&company.other_names) {
            let same = |known: &&str| words(known) == words(name);
            if words(name) != words(&main.name) && !others.iter().any(same) {
                others.push(name);
            }
        }
    }
    let name = html! {
        a href={ "/suppliers/" (main.nit) } { (found.name()) }
        small { "NIT " (nit::display(&main.nit)) }
        @for name in others { small { "También aparece como " (name) } }
    };
    let mut directories: Vec<Directory> =
        found.companies.iter().map(|company| company.directory).collect();
    directories.dedup();
    let mut cells = vec![
        cell(choosing.pick(Some(main), found.name(), name)),
        cell(place_of(found.companies.iter().copied()).unwrap_or_default()),
        cell(status(main)),
        cell(html! {
            (reason(found.rank))
            @for directory in directories { small { (directory.label()) } }
        }),
    ];
    if choosing.verifies() {
        cells.push(cell(choosing.verify(Some(main), true)));
    }
    cells
}

/// State of the registration, in words that do not vouch for the company.
pub fn status(company: &Company) -> Html {
    let status = company.profile.status.as_deref();
    let line = match company.active() {
        Some(true) => Line::Rule,
        Some(false) => Line::Review,
        None => Line::Missing,
    };
    let what = match (company.directory, status) {
        (Directory::Registry, Some(status)) => {
            format!("Matrícula {}", status.to_lowercase())
        }
        (_, Some(status)) => format!("{status} en SECOP II"),
        (_, None) => "Este directorio no lo dice".into(),
    };
    html! {
        (ui::line_with(line, &what))
        @if let Some(year) = company.profile.renewed { small { "Renovada en " (year) } }
    }
}

fn reason(rank: &Rank) -> &'static str {
    match (rank.kind, rank.order[1]) {
        ("exact_nit", _) => "Es el NIT que escribiste",
        ("exact_name", _) => "Se llama igual",
        ("exact_tokens", 0) => "Tiene todas las palabras",
        ("exact_tokens", _) => "Tiene las palabras y otro tipo de sociedad",
        ("one_edit_suggestion", _) => "Cambia una letra",
        _ => "Tiene palabras que empiezan igual",
    }
}

/// Rows with the number asked for that a directory has and Traza does not use.
fn left_out(answer: &Answer) -> Html {
    if !matches!(answer.asked, Asked::Nit(_)) {
        return html! {};
    }
    let mut rows: BTreeSet<(Directory, &str)> = BTreeSet::new();
    for (directory, read) in &answer.readings {
        let reasons = read.iter().flat_map(|read| read.left_out.keys());
        rows.extend(reasons.map(|code| (*directory, *code)));
    }
    html! {
        @for (directory, code) in rows {
            (notice(Tone::Warn, "Hay un registro con ese número que Traza no usa", html! {
                p { "Está en " (directory.spoken()) ". Traza no lo usa porque " (why_left_out(code)) "." }
            }))
        }
    }
}

/// The answer to an activity in one paragraph.
pub fn trade_summary(found: &Trade, activities: &[(&str, &str)]) -> Html {
    let total = found.total();
    html! {
        (fmt::count(total, "empresa activa", "empresas activas"))
        @if let Some(chamber) = &found.chamber { " de la cámara de comercio de " (town(chamber)) }
        @if total == 1 { " tiene " } @else { " tienen " }
        @match activities {
            [(code, name)] => { "la actividad " (code) ", " (inside(name)) "." }
            _ => { "una de " (fmt::int(activities.len() as u64)) " actividades con esas palabras." }
        }
        " Que tengan la actividad no prueba que vendan lo que necesitas."
    }
}

pub fn trade(
    found: &Trade,
    activities: &[(&'static str, &'static str)],
    chosen: Option<&str>,
    page: Option<usize>,
    choosing: &Choosing,
) -> Html {
    let (shown, page, pages) = page_of(&found.companies, page);
    let mut columns = vec![
        Column::new("Empresa"),
        Column::new("Cámara de comercio"),
        Column::fit("Registrada desde"),
        Column::fit("Última renovación"),
    ];
    if choosing.verifies() {
        columns.push(Column::fit(""));
    }
    let row = |company: &Company| {
        let name = html! {
            a href={ "/suppliers/" (company.nit) } { (company.name) }
            small { "NIT " (nit::display(&company.nit)) }
        };
        let profile = &company.profile;
        let mut cells = vec![
            cell(choosing.pick(Some(company), &company.name, name)),
            cell(profile.chamber.clone().unwrap_or_default()),
            cell(profile.registered_on.map(time::date).unwrap_or_default()),
            cell(profile.renewed.map(|year| year.to_string()).unwrap_or_default()),
        ];
        if choosing.verifies() {
            cells.push(cell(choosing.verify(Some(company), true)));
        }
        cells
    };
    html! {
        (which(activities, chosen))
        @if found.companies.is_empty() {
            (ui::empty("Ninguna empresa activa tiene esa actividad ahí", "El registro mercantil solo dice la actividad principal de cada empresa. Prueba con otra actividad o con otra ciudad.", html! {}))
        } @else {
            @if !found.evidence.complete {
                (notice(Tone::Info, "Solo se muestran las primeras en orden alfabético", "Elige la cámara de comercio de tu ciudad para ver menos."))
            }
            (ui::table(columns).label("Empresas de esa actividad").rows(shown.iter().map(row)))
            (files::under(found.companies.len(), page, pages))
        }
        @for (code, count) in &found.left_out {
            p.muted {
                (fmt::count(*count, "registro más no entra", "registros más no entran"))
                " en la lista porque " (why_left_out(code)) "."
            }
        }
    }
}

/// The activities that the words stand for, to keep only one.
fn which(activities: &[(&'static str, &'static str)], chosen: Option<&str>) -> Html {
    if activities.len() < 2 && chosen.is_none() {
        return html! {};
    }
    let link = |code: Option<&str>| {
        Req::current().map(|req| req.with_param("actividad", code)).unwrap_or_default()
    };
    html! {
        section {
            h2 { "Qué actividades tienen esas palabras" }
            ul {
                @for (code, name) in activities {
                    li {
                        @if chosen == Some(*code) { strong { (code) " " (name) } }
                        @else { a href=(link(Some(code))) { (code) " " (name) } }
                    }
                }
            }
            @if chosen.is_some() { p { a href=(link(None)) { "Ver todas" } } }
        }
    }
}

/// Chambers of commerce with companies of the activity.
pub fn chambers(found: &Trade) -> Vec<Choice> {
    let choice = |(name, count): &(String, u64)| {
        Choice::new(name.clone(), format!("{} ({})", town(name), fmt::int(*count)))
    };
    found.chambers.iter().map(choice).collect()
}
