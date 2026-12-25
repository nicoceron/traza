//! What the DANE has asked. A survey without published figures here is a lead to follow, and
//! its questions are never shown as if they were answers.

use std::collections::BTreeSet;

use serde::Deserialize;
use traza_kit::{Error, Str, fmt, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Item, Mark, Origin, Tone},
};

use super::{consumer, notice, page};
use crate::{
    address,
    anda::HOST,
    api::may_read_surveys,
    brief::published::Family,
    estimates::{self, typing},
    measures::survey_period,
    questions::{self, Question},
    surveys::{self, Catalogue, Kind, Lead, Study, Variable, Within},
};

const PATH: &str = "/markets/encuestas";
const PAGE: usize = 20;
const VARIABLES: usize = 100;
/// Questions named under a survey in the results of a search.
const ANSWERS: usize = 3;

pub(super) fn routes() -> Routes {
    Routes::new().page(PATH, list).page("/markets/encuestas/{study_id}", study)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    q: Str<0, 120>,
    #[serde(default)]
    pagina: usize,
}
unchecked!(Wanted);

impl Wanted {
    fn offset(&self, size: usize) -> usize {
        self.pagina.clamp(1, 1_000).saturating_sub(1) * size
    }
}

async fn list(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    may_read_surveys(&caller)?;
    let (found, catalogue) = surveys::leads(&caller.app, &typing(&q.q)).await?;
    let answered = found.iter().filter(|lead| !lead.answers.is_empty()).count();
    let items = found.iter().skip(q.offset(PAGE)).take(PAGE).map(|lead| item(lead, &q.q));
    let results = html! {
        @if found.is_empty() { (nothing(&q.q, &catalogue)) } @else {
            section {
                h2 { (fmt::count(found.len() as i64, "encuesta", "encuestas")) }
                @if (1..found.len()).contains(&answered) {
                    p.muted { "Primero están las que ya tienen cifras." }
                }
                (ui::items(items))
                (ui::pager_for(q.pagina.max(1), found.len().div_ceil(PAGE)))
            }
        }
    };
    let origin = Origin::new("DANE, catálogo de microdatos").href(format!("https://{HOST}"));
    let origin = match catalogue.listed_at {
        Some(at) => origin.at(at),
        None => origin,
    };
    Ok(page("Encuestas del DANE")
        .lead(
            "Busca qué ha preguntado el DANE sobre tu tema. Algunas encuestas ya tienen cifras \
             listas para usar. Las demás son una pista de dónde buscar.",
        )
        .origin(origin)
        .body(html! {
            (incomplete(&catalogue))
            (ui::swap_form(PATH, "#encuestas", html! {
                label.strong for="tema" { "Tema o nombre de la encuesta" }
                div.search {
                    input id="tema" type="search" name="q" value=(q.q) maxlength="120"
                        placeholder="ingresos, mascotas, GEIH" autocomplete="off";
                    button.btn.main type="submit" { "Buscar" }
                }
            }))
            div id="encuestas" { (results) }
        }))
}

/// Why the list has only a few surveys, when the complete one could not be read.
fn incomplete(catalogue: &Catalogue) -> Html {
    let Some(error) = &catalogue.missing else { return html! {} };
    notice(
        Tone::Info,
        "Por ahora solo ves las encuestas con cifras listas.",
        html! {
            "No se pudo leer la lista completa del DANE. " (error.message())
            @if error.is("LIVE_DATA_OFF") { " " a href="/datos" { "Encender consultas en vivo" } }
        },
    )
}

fn nothing(query: &str, catalogue: &Catalogue) -> Html {
    ui::empty(
        &format!("Ninguna encuesta habla de «{query}»"),
        html! {
            "Se buscó en el nombre de " (fmt::count(catalogue.studies.len() as i64, "encuesta", "encuestas"))
            " y en las preguntas que Traza tiene guardadas. Prueba con otra palabra."
        },
        html! {
            (ui::btn(PATH, "Ver todas"))
            a.btn href=(format!("https://{HOST}")) rel="noreferrer" { "Buscar en el DANE" }
        },
    )
}

/// A survey with the reason why it is in the list.
fn item(lead: &Lead, typed: &str) -> Item {
    let path = format!("{PATH}/{}", lead.study.study_id);
    let mut item = Item::new(&*path, title(&lead.study));
    let ready = lead.answers.len() as i64;
    let about = if lead.topic { " sobre eso" } else { "" };
    let count = fmt::count(ready, "pregunta con cifras", "preguntas con cifras");
    item = item.meta(match ready {
        0 if lead.study.figures() > 0 => ui::mark(Mark::Open, "Sin cifras sobre eso"),
        0 => ui::mark(Mark::Open, "Fuente por explorar"),
        _ => ui::mark(Mark::Full, &format!("{count}{about}")),
    });
    if lead.topic && ready > 0 {
        let more = lead.answers.len().saturating_sub(ANSWERS);
        item = item.body(html! {
            @for (index, question) in lead.answers.iter().take(ANSWERS).enumerate() {
                @if index > 0 { ", " }
                a href=(consumer::href(question)) { (question.text) }
            }
            @if more > 0 { " y " (more) " más" }
        });
    }
    if lead.topic && lead.mentions > 0 {
        let said = fmt::count(
            lead.mentions as i64,
            "pregunta de su cuestionario lo menciona",
            "preguntas de su cuestionario lo mencionan",
        );
        item = item.meta(html! { a href=(address(&path, &[("q", typed)])) { (said) } });
    } else if lead.variables > 0 {
        let all = lead.variables as i64;
        item = item.meta(fmt::count(
            all,
            "pregunta en el cuestionario",
            "preguntas en el cuestionario",
        ));
    }
    item
}

/// `Encuesta Nacional de Uso del Tiempo, 2024 a 2025`, without the initials and dashes of the
/// catalogue.
fn title(study: &Study) -> String {
    let (name, period) = study.named();
    let family = study.family.as_deref().and_then(Family::parse);
    let name = match (study.record_type, family) {
        // The title of a publication is the heading of its table.
        (Kind::Publication, Some(family)) => consumer::survey(family).to_owned(),
        _ => name,
    };
    let years = study.years.as_ref();
    let years =
        years.map(|(from, to)| if from == to { from.clone() } else { format!("{from} a {to}") });
    let figures: BTreeSet<&str> =
        estimates::of_study(&study.study_id).map(|row| &*row.period).collect();
    let figures = figures.last().map(|period| survey_period(period));
    match period.or(years).or(figures) {
        Some(when) => format!("{name}, {when}"),
        None => name,
    }
}

fn questions_of(study: &Study) -> Vec<&'static Question<'static>> {
    let own = |question: &&Question| question.figures().any(|row| row.study_id == study.study_id);
    questions::all().iter().filter(own).collect()
}

async fn study(caller: Caller, Path(id): Path<String>, Query(q): Query<Wanted>) -> Out<Page> {
    may_read_surveys(&caller)?;
    let within = Within {
        query: Str::clip(questions::stems(&typing(&q.q)).join(" ")),
        offset: q.offset(VARIABLES),
        limit: serde_json::from_value(VARIABLES.into())?,
    };
    let (detail, study) = surveys::open(&caller.app, &id, &within).await.map_err(|error| {
        if error.is("SURVEY_NOT_FOUND") {
            return Error::missing(
                "SURVEY_NOT_FOUND",
                "Esa encuesta no está en la lista que Traza conoce. Puede faltar porque la lista \
                 completa del DANE no se ha leído.",
            );
        }
        error
    })?;
    let ready = questions_of(&study);
    let mut facts = vec![("Cómo se consulta", html! { (access(&study)) })];
    if let Some(code) = &study.idno {
        facts.push(("Código en el DANE", html! { (code) }));
    }
    let origin = Origin::new("DANE, ficha de la encuesta").href(&*study.study_url);
    let origin = match detail.study.source_observed_at {
        Some(at) => origin.at(at),
        None => origin,
    };
    Ok(page(title(&study))
        .crumb(PATH, "Encuestas del DANE")
        .actions(html! {
            a.btn href=(study.study_url) rel="noreferrer" { "Abrir en el DANE" }
        })
        .origin(origin)
        .body(html! {
            div.stack style="gap:2.5rem" {
                (ui::facts(facts))
                section {
                    @if ready.is_empty() { (lead()) } @else {
                        h2 { "Cifras listas para usar" }
                        (ui::items(consumer::entries(&ready, false)))
                    }
                }
                @if study.record_type == Kind::Study {
                    section {
                        h2 { "Qué preguntó" }
                        @if detail.study.variable_count == 0 {
                            p.muted {
                                "La lista de preguntas no está guardada y no se pudo leer ahora. "
                                "Está en la ficha del DANE."
                            }
                        } @else {
                            p.muted {
                                "Son los datos que el DANE guardó de cada persona u hogar. No son resultados."
                            }
                            (ui::swap_form(&format!("{PATH}/{}", study.study_id), "#preguntas", html! {
                                (ui::search("q", "Buscar en las preguntas").value(&q.q).max(120)
                                    .placeholder("ingreso, edad, internet"))
                                noscript { button.btn type="submit" { "Buscar" } }
                            }))
                            div id="preguntas" .stack.tight {
                                @if detail.total == 0 { p { "Ninguna pregunta dice eso." } }
                                @else {
                                    p.muted { (fmt::count(detail.total as i64, "pregunta", "preguntas")) }
                                    (asked(&detail.variables))
                                    (ui::pager_for(q.pagina.max(1), detail.total.div_ceil(VARIABLES)))
                                }
                            }
                        }
                    }
                }
            }
        }))
}

/// What to do with a survey that has no figures here.
fn lead() -> Html {
    html! {
        h2 { "Es una fuente por explorar" }
        p {
            "Traza no tiene resultados de esta encuesta. Tampoco los calcula con las respuestas de "
            "cada persona, porque hay que aplicar los pesos de la muestra y su margen de error, y "
            "ese cálculo no está validado aquí. Busca sus resultados en la ficha del DANE o en sus "
            "boletines."
        }
    }
}

fn asked(variables: &[Variable]) -> Html {
    let rows = variables.iter().map(|variable| {
        vec![
            ui::cell(variable.label.as_deref().unwrap_or("Sin descripción")),
            ui::cell(variable.module.as_deref().unwrap_or_default()),
            ui::cell(html! { code { (variable.code.as_deref().unwrap_or_default()) } }),
        ]
    });
    let columns = ["Pregunta o dato", "Parte del cuestionario", "Código"];
    html! { (ui::table(columns).label("Preguntas del cuestionario").rows(rows)) }
}

/// How the DANE lets people use the records.
fn access(study: &Study) -> &'static str {
    match study.access.as_deref() {
        Some("open" | "direct") => "Los datos se descargan sin registro",
        Some("public") => "Los datos se descargan con un registro gratuito",
        Some("licensed") => "Hay que pedirle permiso al DANE",
        Some("remote") => "Los datos se consultan en un sitio aparte",
        Some("enclave" | "data_enclave") => "Los datos solo se consultan en una sala del DANE",
        Some("data_na") => "El DANE no entrega los datos",
        _ => "Se publican los resultados",
    }
}
