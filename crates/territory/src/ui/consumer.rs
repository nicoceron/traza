//! What people do, have and spend, from published surveys: a topic, a question and every figure
//! that answers it. None of these figures belongs to a municipality unless the survey says so.

use std::collections::BTreeSet;

use serde::Deserialize;
use traza_kit::{Error, Result, Str, fmt, text::together, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html, options,
    ui::{self, Item, Origin, Tone},
};

use super::{
    figures::{table, title},
    keep::{self, Asked},
    notice, page,
};
use crate::{
    address,
    api::may_read_surveys,
    brief::{
        care::Annex,
        published::{Family, Request},
    },
    estimates::{self, Published, typing},
    measures::survey_period,
    questions::{self, Question, Table},
};

/// Figures of one brief, and briefs of one save.
const CELLS: usize = 20;
const MAX_BRIEFS: usize = 6;

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/markets/consumo", topics)
        .page("/markets/consumo/guardar", review)
        .page("/markets/consumo/{key}", question)
}

/// The survey behind a topic, as the DANE calls it.
pub fn survey(family: Family) -> &'static str {
    match family {
        Family::Culture => "Encuesta de Consumo Cultural",
        Family::Time => "Encuesta Nacional de Uso del Tiempo",
        Family::Reading => "Encuesta Nacional de Lectura y Escritura",
        Family::Spending => "Encuesta Nacional de Presupuestos de los Hogares",
        Family::Digital => "Encuesta de Tecnologías de la Información en Hogares",
        Family::Living => "Encuesta Nacional de Calidad de Vida",
        Family::Travel => "Encuesta de Gasto Interno en Turismo",
        Family::SmallBusiness => "Encuesta de Micronegocios",
        Family::BogotaRegion => "Encuesta Multipropósito de Bogotá y Cundinamarca",
    }
}

fn of(family: Family) -> impl Iterator<Item = &'static Question<'static>> {
    questions::all().iter().filter(move |question| question.family == family.as_str())
}

/// Periods of some questions, such as `2024 y 2026`.
fn periods<'q>(questions: impl IntoIterator<Item = &'q Question<'static>>) -> String {
    let periods: BTreeSet<&str> =
        questions.into_iter().flat_map(|q| q.tables.iter().map(|table| table.period)).collect();
    together(&periods.into_iter().map(survey_period).collect::<Vec<_>>(), "y")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    familia: Option<Family>,
    #[serde(default)]
    q: Str<0, 120>,
}
unchecked!(Wanted);

async fn topics(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    may_read_surveys(&caller)?;
    let words = typing(&q.q);
    let (found, whole) = match q.familia {
        Some(family) if words.is_empty() => (of(family).collect(), true),
        family => {
            let found = questions::about(&words, family.map(|family| family.as_str()));
            (found.questions, found.whole)
        }
    };
    let results = html! {
        @if q.familia.is_none() && words.is_empty() {
            section { h2 { "Temas" } (ui::items(Family::ALL.iter().map(topic))) }
        } @else if found.is_empty() { (nothing(&q)) }
        @else {
            @let count = found.len() as i64;
            section {
                h2 {
                    @if whole { (fmt::count(count, "pregunta con cifras", "preguntas con cifras")) }
                    @else { (fmt::count(count, "pregunta habla", "preguntas hablan")) " de una parte" }
                }
                @if !whole { p.muted { "Ninguna pregunta habla de todo lo que escribiste." } }
                @if let Some(family) = q.familia {
                    p.muted { (survey(family)) ", " (periods(of(family))) "." }
                }
                (ui::items(entries(&found, q.familia.is_none())))
            }
        }
    };
    Ok(page("Qué hacen y en qué gastan las personas")
        .lead(
            "Cifras que el DANE publicó de sus encuestas, con su margen de error y las personas que \
             describen.",
        )
        .actions(ui::btn("/markets/encuestas", "Ver todas las encuestas"))
        .origin(Origin::new("DANE, anexos de resultados de sus encuestas"))
        .body(html! {
            (ui::swap_form("/markets/consumo", "#preguntas", html! {
                div.filters {
                    div.wide {
                        (ui::search("q", "Qué te interesa").value(&q.q).max(120)
                            .placeholder("libros, mascotas, internet, turismo"))
                    }
                    div.wide {
                        (ui::select("familia", "Tema", options!(Family)).sometimes()
                            .placeholder("Todos los temas")
                            .maybe(q.familia))
                    }
                    noscript { button.btn type="submit" { "Buscar" } }
                }
            }))
            div id="preguntas" { (results) }
        }))
}

fn topic(family: &Family) -> Item {
    let count = of(*family).count();
    Item::new(address("/markets/consumo", &[("familia", family.as_str())]), family.label()).body(
        format!(
            "{}, {}. {}.",
            survey(*family),
            periods(of(*family)),
            fmt::count(count as i64, "pregunta", "preguntas")
        ),
    )
}

fn nothing(q: &Wanted) -> Html {
    let more = address("/markets/encuestas", &[("q", &q.q)]);
    ui::empty(
        "Ninguna cifra publicada habla de eso",
        "Prueba con una palabra más general. Que no aparezca aquí no quiere decir que nadie lo haga.",
        html! {
            (ui::btn(&more, "Buscar en todas las encuestas"))
            (ui::link_btn("/markets/consumo", "Ver los temas"))
        },
    )
}

/// Questions of a list. An activity of the time use survey comes with the parts it is made of.
pub fn entries(found: &[&'static Question<'static>], mixed: bool) -> Vec<Item> {
    let mut groups: Vec<Vec<&'static Question<'static>>> = Vec::new();
    for question in found {
        let beside = groups.iter_mut().find(|group| {
            question.family == Family::Time.as_str()
                && group[0].family == question.family
                && group[0].sheet() == question.sheet()
        });
        match beside {
            Some(group) => group.push(question),
            None => groups.push(vec![question]),
        }
    }
    let entry = |mut group: Vec<&'static Question<'static>>| {
        group.sort_by_key(|question| std::cmp::Reverse(question.figures().count()));
        let main = group[0];
        let mut people: Vec<&str> = Vec::new();
        for table in &main.tables {
            if !people.contains(&table.population.as_str()) {
                people.push(&table.population);
            }
        }
        let item = Item::new(href(main), &main.text).body(html! {
            @if group.len() > 1 {
                "Por separado, "
                @for (index, part) in group[1..].iter().enumerate() {
                    @if index > 0 { ", " }
                    a href=(href(part)) { (part.text.to_lowercase()) }
                }
                "."
            } @else { (people.join(". ")) "." }
        });
        if mixed { item.meta(origin(main)) } else { item }
    };
    groups.into_iter().map(entry).collect()
}

pub fn href(question: &Question) -> String {
    format!("/markets/consumo/{}", question.key)
}

/// The page of a question, open on one of its annexes.
pub fn opened(question: &Question, annex: Option<Annex>) -> String {
    let asked = annex.map(|annex| ("anexo", annex.as_str()));
    address(&href(question), asked.as_slice())
}

/// The survey a question comes from and its periods.
pub fn origin(question: &Question<'static>) -> String {
    let survey = Family::parse(question.family).map_or(question.family, survey);
    format!("{survey}, {}", periods([question]))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Shown {
    anexo: Option<Annex>,
}
unchecked!(Shown);

async fn question(caller: Caller, Path(key): Path<String>, Query(q): Query<Shown>) -> Out<Page> {
    may_read_surveys(&caller)?;
    let question = questions::get(&key).ok_or_else(|| {
        Error::missing(
            "SURVEY_QUESTION_NOT_FOUND",
            "Esa pregunta no está entre las cifras publicadas.",
        )
    })?;
    let family = Family::parse(question.family).unwrap_or(Family::Culture);
    // The two annexes of the time use survey measure the same thing in two ways.
    let annexes = question.tables.iter().any(|table| table.annex.is_some());
    let annex = annexes.then(|| q.anexo.unwrap_or(Annex::COMPLETE));
    let tables: Vec<_> =
        question.tables.iter().filter(|table| annex.is_none() || table.annex == annex).collect();
    let keeps = keep::allowed(&caller);
    let list = address("/markets/consumo", &[("familia", family.as_str())]);
    // One table of each measure is in sight. The rest are one step away.
    let mut units: Vec<&str> = Vec::new();
    let (open, folded): (Vec<&Table>, Vec<&Table>) = tables.into_iter().partition(|table| {
        let first = !units.contains(&table.unit) && units.len() < 2;
        if first {
            units.push(table.unit);
        }
        first
    });
    let body = html! {
        (ui::hidden("pregunta", &question.key))
        @if let Some(annex) = annex { (ui::hidden("anexo", annex.as_str())) }
        div.stack style="gap:2.5rem" {
            @for figures in &open {
                section { h2 { (title(figures)) } (table(figures, keeps)) }
            }
            @if !folded.is_empty() {
                section {
                    h2 { "Más detalle" }
                    div {
                        @for figures in &folded {
                            (ui::more(&title(figures), table(figures, keeps)))
                        }
                    }
                }
            }
            @if keeps {
                div.row {
                    button.btn.main type="submit" { "Guardar las filas marcadas" }
                    span.muted { "Marca en las tablas las filas que quieras llevar a un caso." }
                }
            }
        }
    };
    Ok(page(question.text.as_str())
        .crumb("/markets/consumo", "Consumo")
        .crumb(list, family.label())
        .lead(html! { (survey(family)) ", " (periods([question])) ". " (reach(family)) })
        .origins(sources(question))
        .body(html! {
            @if let Some(annex) = annex {
                div.stack.tight {
                    (ui::chips("anexo", Some(annex.as_str()), &[
                        (Some(Annex::EightRegions.as_str()), "Con ocho regiones".into()),
                        (Some(Annex::Comparable.as_str()), "Comparable con encuestas anteriores".into()),
                    ]))
                    p.muted { "El DANE calculó esta encuesta de dos maneras. No mezcles cifras de una con las de la otra." }
                }
            }
            @if keeps { form method="get" action="/markets/consumo/guardar" { (body) } } @else { (body) }
            p.muted {
                "Si los rangos de dos grupos se cruzan, la diferencia entre ellos puede ser solo del azar de la muestra."
            }
        }))
}

/// Whom a survey never describes, so nobody reads it as the figure of a place.
fn reach(family: Family) -> &'static str {
    match family {
        Family::BogotaRegion => "Solo describe los lugares que nombra.",
        Family::Travel | Family::SmallBusiness => {
            "Describe 24 ciudades y sus alrededores en conjunto, no a cada una."
        }
        _ => "Describe al país y sus regiones. No se puede filtrar por municipio.",
    }
}

/// The annex and the sheet behind each figure.
fn sources(question: &Question) -> Vec<Origin> {
    let sheets: BTreeSet<(&str, &str)> =
        question.figures().map(|row| (&*row.source_url, row.sheet())).collect();
    let urls: BTreeSet<&str> = sheets.iter().map(|(url, _)| *url).collect();
    urls.into_iter()
        .map(|url| {
            let own = sheets.iter().filter(|(other, _)| *other == url);
            let names: Vec<String> = own.map(|(_, sheet)| sheet.replace('_', " ")).collect();
            let file = url.rsplit('/').next().unwrap_or_default();
            Origin::new(format!("DANE, anexo {file}"))
                .href(url)
                .note(format!("En la hoja {}", together(&names, "y")))
        })
        .collect()
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Picked {
    /// Figures of each chosen row, separated by commas.
    #[serde(default)]
    cifra: Vec<String>,
    /// The page they were chosen on.
    pregunta: Option<String>,
    anexo: Option<Annex>,
}
unchecked!(Picked);

/// The chosen rows as the case will show them.
async fn review(caller: Caller, Query(q): Query<Picked>) -> Out<Page> {
    may_read_surveys(&caller)?;
    if !keep::allowed(&caller) {
        caller.require(crate::brief::ADD)?;
    }
    let mut rows: Vec<&'static Published> = Vec::new();
    for id in q.cifra.iter().flat_map(|ids| ids.split(',')) {
        let row = estimates::get(id).ok_or_else(|| {
            Error::missing("SURVEY_FIGURE_NOT_FOUND", "Una de las cifras marcadas ya no existe.")
        })?;
        if !rows.iter().any(|known| known.indicator_id == row.indicator_id) {
            rows.push(row);
        }
    }
    let chosen = questions::group(rows.iter().copied());
    let from = chosen.first().or_else(|| questions::get(q.pregunta.as_deref()?));
    let annex = q.anexo.or_else(|| chosen.first()?.annex());
    let back = from.map_or_else(|| "/markets/consumo".into(), |one| opened(one, annex));
    let page = page("Guardar en un caso").crumb("/markets/consumo", "Consumo");
    let page = match from {
        Some(question) => page.crumb(&back, question.text.as_str()),
        None => page,
    };
    if rows.is_empty() {
        return Ok(page.body(ui::empty(
            "No marcaste ninguna fila",
            "Vuelve a la pregunta y marca en las tablas lo que quieras guardar.",
            ui::main_btn(&back, "Volver a las cifras"),
        )));
    }
    if rows.len() > CELLS * MAX_BRIEFS {
        return Ok(page.body(notice(
            Tone::Warn,
            "Son demasiadas cifras.",
            html! { "Marcaste " (rows.len()) ". Vuelve y deja hasta " (CELLS * MAX_BRIEFS) "." },
        )));
    }
    let asked = rows.chunks(CELLS).map(asked).collect::<Result<Vec<_>>>()?;
    let shown = keep::read(&caller, &asked)?;
    let name = from.map(|question| question.text.clone());
    let lead = html! {
        "El caso guarda estas cifras con su margen, su población y su periodo."
        (keep::way_down())
    };
    Ok(page.lead(lead).body(html! {
        div.split {
            section {
                h2 { "Las cifras que se guardan" }
                (keep::request(&asked)?)
                @for one in &shown { (one.drawing) }
                p { a href=(back) { "Cambiar las filas" } }
            }
            (keep::forms(&caller, &name.unwrap_or_default())?)
        }
    }))
}

fn asked(rows: &[&'static Published]) -> Result<Asked> {
    let questions: Vec<String> =
        questions::group(rows.iter().copied()).into_iter().map(|q| q.text).collect();
    let question = "Qué publica el DANE sobre lo que hacen y gastan las personas";
    Ok(Asked::Figures(Request::new(&together(&questions, "y"), question, rows)?))
}
