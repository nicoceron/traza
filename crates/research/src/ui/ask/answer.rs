//! An answer, with the records that prove each sentence and what was done to find them.

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use serde::Deserialize;
use traza_cases::{
    folder::{self, AddNote},
    ui::back,
};
use traza_kit::{At, Error, Identifier, Str, error::explain, fmt, text::excerpt, unchecked};
use traza_market::names;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Origin, Tone},
};

use super::{
    super::{HERE, NEW, address, ago, cases, page, record::told, records::title, sentences},
    PATH, asks, status,
};
use crate::{
    agent::{
        Class, Part, Receipt, Record, Status,
        claude::called,
        store::{self, Sheet},
    },
    observe::{Kind, SAMPLE},
    store::RUN as PLANS,
    words,
};

/// Longest question that still reads as a title.
const TITLE: usize = 140;
/// Longest question that can become a plan.
const PLANNED: usize = 500;

pub(super) fn routes() -> Routes {
    let below = |rest: &str| format!("{PATH}/{{id}}{rest}");
    Routes::new().page(&below(""), show).form(&below("/caso"), keep).form(&below("/borrar"), delete)
}

async fn show(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (sheet, names) = caller.read(|tx| Ok((store::sheet(tx, &id)?, tx.names()?)))?;
    let busy = sheet.state.status.going();
    let short = excerpt(&sheet.question, TITLE);
    let whole = short == sheet.question;
    let own = sheet.state.principal_id == caller.viewer.principal;
    let mut page = page(short)
        .crumb(HERE, "Investigaciones")
        .crumb(PATH, "Preguntas")
        .style("answer.css")
        .origins(origins(&sheet.records));
    if !whole {
        page = page.lead(sheet.question.as_str());
    }
    Ok(page.body(html! {
        div.stack id="respuesta" data-poll=[busy.then_some("1500")] {
            div.row {
                span data-say[!busy] { (status(sheet.state.status)) }
                span { "Preguntó " (names.of(&sheet.state.principal_id)) " " (ago(sheet.state.created_at)) "." }
            }
            @if busy {
                (steps(&sheet.receipts))
            } @else {
                (answer(&sheet))
                (orders(&caller, &sheet, own)?)
                (records(&sheet))
                (ui::more("Cómo se respondió", made(&sheet)))
            }
        }
    }))
}

fn answer(sheet: &Sheet) -> Html {
    let result = sheet.state.result.as_ref();
    let caveats = result.map(|result| result.caveats.as_slice()).unwrap_or_default();
    let left = result.map(|result| result.unresolved_questions.as_slice()).unwrap_or_default();
    let why = sheet.state.safe_error_code.as_deref().and_then(explain);
    let guesses = sheet
        .parts
        .iter()
        .flat_map(|part| &part.frases)
        .any(|sentence| sentence.clase == Class::Inferencia);
    html! {
        @if sheet.sample { p { "Esta respuesta usa datos de ejemplo, inventados." } }
        @if let Some(why) = why { (ui::note(Tone::Warn, "", why)) }
        @if !sheet.parts.is_empty() {
            div.answer { @for part in &sheet.parts { (one(part, &sheet.records)) } }
            p {
                "La escribió Claude. Abre los registros antes de decidir algo con ella."
                @if guesses { " Lo que tiene una línea punteada es una interpretación." }
            }
        }
        @if !caveats.is_empty() {
            section { h2 { "Ten en cuenta" } ul { @for caveat in caveats { li { (caveat) } } } }
        }
        @if !left.is_empty() {
            section { h2 { "Quedó sin responder" } ul { @for one in left { li { (one) } } } }
        }
    }
}

fn one(part: &Part, records: &[Record]) -> Html {
    let number = |id: &String| records.iter().position(|one| one.record_id == *id);
    html! {
        section {
            @if let Some(title) = &part.titulo { h2 { (title) } }
            p {
                @for sentence in &part.frases {
                    // An amount never parts from its sign at the end of a line.
                    @let text = sentence.texto.replace("$ ", "$\u{a0}");
                    @if sentence.clase == Class::Inferencia { span.guess { (text) } }
                    @else { (text) }
                    @for at in sentence.registros.iter().filter_map(number) { (cite(at)) }
                    " "
                }
            }
        }
    }
}

/// The number of a record, which leads to it.
fn cite(at: usize) -> Html {
    let number = at + 1;
    html! { sup { a href={ "#registro-" (number) } aria-label={ "Registro " (number) } { (number) } } }
}

fn records(sheet: &Sheet) -> Html {
    html! {
        @if !sheet.records.is_empty() {
            section {
                h2 { "Los registros" }
                div { @for (at, record) in sheet.records.iter().enumerate() { (entry(at + 1, record, &sheet.records)) } }
            }
        }
    }
}

fn entry(number: usize, record: &Record, all: &[Record]) -> Html {
    let buyer = record.entity.as_ref().filter(|_| record.kind == Kind::Purchase);
    let source = words::source(&record.locator.source_id).0;
    // The page already says once that the data are made up.
    let limits: Vec<&str> =
        record.limitations.iter().map(String::as_str).filter(|limit| *limit != SAMPLE).collect();
    html! {
        details.more id={ "registro-" (number) } {
            summary {
                span {
                    (number) ". " (title(record))
                    small { @if let Some(buyer) = buyer { (names::title(&buyer.label)) ". " } (source) }
                }
            }
            div.stack.tight {
                (told(record))
                (sentences(&limits))
                @if !record.derived_from.is_empty() { p { "Traza lo calculó con " (used(record, all)) "." } }
                @if let Some(url) = &record.locator.source_url {
                    p { a href=(url) target="_blank" rel="noopener noreferrer" { "Abrir en la fuente" } }
                }
            }
        }
    }
}

/// The records behind a calculation, by their numbers on the page.
fn used(record: &Record, all: &[Record]) -> Html {
    let at = |id: &String| all.iter().position(|one| one.record_id == *id);
    let mut numbers: Vec<usize> = record.derived_from.iter().filter_map(at).collect();
    numbers.sort_unstable();
    let last = numbers.len().saturating_sub(1);
    html! {
        (if last == 0 { "el registro " } else { "los registros " })
        @for (order, at) in numbers.iter().enumerate() {
            @if order > 0 { (if order == last { " y " } else { ", " }) }
            a href={ "#registro-" (at + 1) } { (at + 1) }
        }
    }
}

/// What was asked to the sources, one thing after another.
fn steps(receipts: &[Receipt]) -> Html {
    html! {
        @if receipts.is_empty() {
            p { "Claude está leyendo la pregunta." }
        } @else {
            ol {
                @for receipt in receipts {
                    li {
                        (receipt.said) ". " (outcome(receipt))
                        @if let Some(sql) = &receipt.sql { pre { code { (sql) } } }
                    }
                }
            }
        }
    }
}

fn outcome(receipt: &Receipt) -> Html {
    match &receipt.error {
        Some(code) => {
            let why = explain(code).or(receipt.why.as_deref()).unwrap_or_default();
            html! { "No se pudo. " (why) }
        }
        None if receipt.records == 0 => html! {},
        None => html! { (fmt::count(receipt.records as i64, "registro", "registros")) "." },
    }
}

fn made(sheet: &Sheet) -> Html {
    let result = sheet.state.result.as_ref();
    html! {
        @if !sheet.receipts.is_empty() { (steps(&sheet.receipts)) }
        @if let Some(result) = result {
            p {
                @if !result.model.is_empty() { "Respondió " (called(&result.model)) ". " }
                "Tardó " (fmt::count((result.duration_ms.div_ceil(1_000)).cast_signed(), "segundo", "segundos"))
                " y costó US$ " (cost(result.estimated_cost_usd)) "."
            }
        }
    }
}

/// Dollars, with the cents that something cheap needs to say something.
pub(super) fn cost(value: Decimal) -> String {
    let places = if value.is_zero() || value >= Decimal::ONE { 2 } else { 3 };
    fmt::dec(value, places)
}

fn origins(records: &[Record]) -> Vec<Origin> {
    let mut read: BTreeMap<&str, At> = BTreeMap::new();
    for record in records.iter().filter(|record| record.derived_from.is_empty()) {
        let at = read.entry(&record.locator.source_id).or_insert(record.locator.retrieved_at);
        *at = record.locator.retrieved_at.max(*at);
    }
    let origin = |(id, at): (&str, At)| {
        let (name, href) = words::source(id);
        let origin = Origin::new(name).at(at);
        if let Some(href) = href { origin.href(href) } else { origin }
    };
    read.into_iter().map(origin).collect()
}

/// What can be done with the answer.
fn orders(caller: &Caller, sheet: &Sheet, own: bool) -> traza_kit::Result<Html> {
    let id = &sheet.state.agent_run_id;
    let written = sheet.state.result.as_ref().is_some_and(|one| one.answer_markdown.is_some());
    let cases = if written && caller.can("case:write") { cases(caller)? } else { Vec::new() };
    let named: Vec<_> = cases.into_iter().map(|one| (one.case_id, one.name)).collect();
    let short = sheet.question.chars().count() <= PLANNED;
    let plan = address(NEW, [("pregunta", &sheet.question)]);
    let wants = sheet.wants.as_str().to_owned();
    let case = sheet.case_id.clone().unwrap_or_default();
    let again =
        address(PATH, [("pregunta", sheet.question.clone()), ("caso", case), ("recibir", wants)]);
    Ok(html! {
        div.row {
            @if !named.is_empty() { (ui::button_dialog("guardar", "Guardar en un caso", "")) }
            @if caller.can(PLANS) && short && sheet.state.status != Status::Blocked {
                (ui::btn(&plan, "Convertir en investigación"))
            }
            @if own && asks(caller)? { (ui::btn(&again, "Preguntar de nuevo")) }
            @if own { (ui::button_dialog("borrar", "Borrar", "quiet")) }
        }
        @if !named.is_empty() {
            (ui::dialog("guardar", "Guardar en un caso", ui::form(&format!("{PATH}/{id}/caso"), html! {
                (ui::select("caso", "Caso", ui::choices(named)).maybe(sheet.case_id.as_deref())
                    .hint("Queda como una nota, con sus fuentes."))
                (ui::submit("Guardar"))
            })))
        }
        @if own {
            (ui::dialog("borrar", "Borrar la pregunta", ui::form(&format!("{PATH}/{id}/borrar"), html! {
                p { "Se borran la pregunta, la respuesta y los registros que leyó. Las notas que guardaste en un caso siguen ahí." }
                div.row { button.btn.danger type="submit" { "Borrar" } }
            })))
        }
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Kept {
    caso: Identifier,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Gone {}
unchecked!(Kept, Gone);

async fn keep(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Kept>,
) -> Out<Response> {
    let case = caller.write(|tx| {
        let sheet = store::sheet(tx, &id)?;
        let result = sheet.state.result.as_ref();
        let (Some(text), Some(result)) =
            (result.and_then(|one| one.answer_markdown.as_ref()), result)
        else {
            return Err(Error::conflict("AGENT_ANSWER_EMPTY", "Esta pregunta no tiene respuesta."));
        };
        let body =
            format!("Respuesta de Claude a «{}»\n\n{}", sheet.question, text.replace("## ", ""));
        let note = AddNote { body: Str::clip(&body), evidence: result.evidence.clone() };
        folder::add_note(tx, &form.caso, &note, &key, Some("assistant"))
    })?;
    Ok(back(&case.case_id, "", "La respuesta quedó como una nota"))
}

async fn delete(caller: Caller, Path(id): Path<String>, Form(_, _): Form<Gone>) -> Out<Response> {
    caller.write(|tx| store::delete(tx, &id))?;
    Ok(redirect_with(PATH, "La pregunta se borró."))
}
