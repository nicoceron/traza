//! What every list said about somebody, with the reasons to believe it and to doubt it.

use std::time::Duration;

use traza_kit::{At, Result, fmt, time};
use traza_web::{
    Caller, Html, Page, html,
    ui::{self, Cell, Column, Origin, Section, Tone, cell},
};

use super::{
    super::{
        lists::{gaps, record, result},
        parts::{EXTRA, outside, step},
    },
    start::{by_hand, start, switched_off},
};
use crate::{
    companies::{Asked, Company, known, place_of},
    lists::{self, Answer, LISTS, Record, Screened, State, Subject, Trouble, Who, unread},
    portal::paused,
};

/// Patience for lists that have to be read from their source.
const PATIENCE: Duration = Duration::from_secs(40);

pub(super) async fn answer(
    caller: &Caller,
    subject: Subject,
    companies: &[Company],
    doubt: Html,
) -> Result<Page> {
    let every: Vec<_> = LISTS.iter().collect();
    lists::ready(&caller.app, &every, PATIENCE).await;
    let screened = match lists::screen(&caller.app, &caller.actor, &subject).await {
        // Nobody can compare on pause. The question stays written, next to what a person can
        // still look up.
        Err(error) if paused(&error).is_some() => {
            let number = subject.number.as_deref().unwrap_or_default();
            return start(caller, &subject.name, number, html! {});
        }
        screened => screened?,
    };
    let suggested = suggestions(caller, &subject).await;
    let found: Vec<&Answer> = ordered(&screened);
    let hits = screened.hits();
    let similar: Vec<(&Answer, Vec<Record>)> = found
        .iter()
        .map(|answer| (*answer, answer.similar.iter().map(Record::from).collect()))
        .filter(|(_, records): &(_, Vec<Record>)| !records.is_empty())
        .collect();
    let many = similar.iter().map(|(_, records)| records.len() as u64).sum::<u64>();
    Ok(Page::new(&subject.name, Section::Screening)
        .crumb("/screening", "Revisar en listas")
        .lead(verdict(&screened))
        .actions(next_step(&subject, companies))
        .origin(origin(&screened))
        .body(html! {
            @if nothing_read(&screened) { (switched_off()) }
            (doubt)
            div.split {
                div.stack {
                    @if hits > 0 {
                        section.stack {
                            div {
                                h2 { "Posibles coincidencias" }
                                p.muted { "Compara los datos antes de concluir. Traza no decide si es la misma." }
                            }
                            @for answer in &found {
                                @for hit in &answer.hits { (record(answer.list, &Record::from(hit))) }
                                @if answer.cut {
                                    (ui::note(Tone::Warn, "Hay más coincidencias de las que se muestran", "El nombre es demasiado general. Escribe el nombre completo o el número."))
                                }
                            }
                        }
                    }
                    section { h2 { "Resultado por lista" } (table(&found)) }
                    @if many > 0 {
                        (ui::more(&fmt::count(many, "nombre parecido que no cuenta como coincidencia", "nombres parecidos que no cuentan como coincidencia"), html! {
                            div.stack {
                                @for (answer, records) in &similar {
                                    @for item in records { (record(answer.list, item)) }
                                }
                            }
                        }))
                    }
                }
                aside.stack {
                    (who(&subject, companies, &suggested))
                    (by_hand())
                }
            }
        }))
}

/// Whether no list answered because sources are off.
fn nothing_read(screened: &Screened) -> bool {
    let read = [State::Found, State::Clear, State::Partial].map(|state| screened.count(state));
    let off = |answer: &Answer| answer.trouble.as_ref().is_some_and(|t| t.code == "LIVE_DATA_OFF");
    read == [0; 3] && screened.lists.iter().any(off)
}

/// Answers in the order somebody should read them.
fn ordered(screened: &Screened) -> Vec<&Answer> {
    let place = |state| match state {
        State::Found => 0,
        State::Unread => 1,
        State::Partial => 2,
        State::Clear => 3,
        State::Other => 4,
    };
    let mut answers: Vec<&Answer> = screened.lists.iter().collect();
    answers.sort_by_key(|answer| place(answer.state));
    answers
}

/// The answer in one paragraph. Finding nothing never reads as approval.
fn verdict(screened: &Screened) -> Html {
    let hits = screened.hits() as u64;
    let with = screened.count(State::Found) as u64;
    let clear = screened.count(State::Clear) as u64;
    let unread = (screened.count(State::Unread) + screened.count(State::Partial)) as u64;
    let lists = |count| fmt::count(count, "lista", "listas");
    html! {
        @if hits > 0 {
            strong { (fmt::count(hits, "posible coincidencia", "posibles coincidencias")) }
            " en " (lists(with)) ". Compara los datos antes de decidir."
        } @else if clear > 0 {
            "No aparece en " (lists(clear)) " que se " @if clear == 1 { "consultó" } @else { "consultaron" }
            " completas. Eso no prueba que no tenga problemas en otra parte."
        } @else {
            "Ninguna lista se pudo consultar completa, así que todavía no hay respuesta."
        }
        @if unread > 0 && (hits > 0 || clear > 0) {
            " " (fmt::count(unread, "lista quedó sin consultar.", "listas quedaron sin consultar."))
        }
    }
}

fn origin(screened: &Screened) -> Origin {
    let origin = Origin::new("Listas oficiales").at(screened.checked_at);
    if screened.lists.iter().any(|answer| answer.sample) {
        return origin.note("Datos de ejemplo, inventados");
    }
    origin
}

fn table(answers: &[&Answer]) -> Html {
    let columns = [
        Column::new("Lista"),
        Column::new("Resultado"),
        Column::new("Fecha de la lista"),
        Column::new("Cómo se comparó"),
    ];
    html! { (ui::table(columns).label("Resultado por lista").rows(answers.iter().map(|answer| row(answer)))) }
}

/// Why the copy of a list is older than it should be.
fn not_renewed(trouble: &Trouble) -> String {
    if trouble.code == "LIVE_DATA_OFF" {
        return "No se ha renovado porque las consultas en vivo están apagadas.".into();
    }
    format!("No se pudo renovar. {}", trouble.message)
}

fn row(answer: &Answer) -> Vec<Cell> {
    let list = answer.list;
    let trouble = answer.trouble.as_ref();
    let published = answer.published.as_deref().and_then(At::parse);
    vec![
        cell(html! { (outside(list.page, list.name())) small { (list.publisher) } }),
        cell(html! {
            (result(answer.state))
            @match answer.state {
                State::Found => small { (fmt::count(answer.hits.len() as u64, "registro por comparar", "registros por comparar")) },
                State::Unread => small {
                    (unread(list.id, trouble.map_or("", |trouble| &trouble.code), trouble.map_or("", |trouble| &trouble.message)))
                },
                State::Other => small { "Solo trae personas" },
                _ => {}
            }
            (gaps(&answer.gaps))
        }),
        cell(html! {
            @if let Some(at) = published { (time::moment(at)) }
            @else if answer.read_at.is_some() { "La fuente no la dice" }
            @else { span.muted { "Sin consultar" } }
            @if let Some(at) = answer.read_at { small { "Leída el " (time::moment(at)) } }
            @if let (Some(trouble), true) = (trouble, answer.read_at.is_some()) {
                small { (not_renewed(trouble)) }
            }
        }),
        cell(html! {
            @if matches!(answer.state, State::Unread | State::Other) { span.muted { "Sin comparar" } }
            @else {
                (answer.compared)
                @if answer.records > 0 { small { (fmt::count(answer.records, "registro", "registros")) } }
            }
        }),
    ]
}

/// Companies with that name, when nobody gave a number.
async fn suggestions(caller: &Caller, subject: &Subject) -> Vec<Company> {
    if subject.number.is_some() || subject.who == Some(Who::Person) {
        return Vec::new();
    }
    let Ok(asked) = Asked::parse(&subject.name) else { return Vec::new() };
    let read = tokio::time::timeout(EXTRA, known::look(&caller.app, &asked)).await;
    let Ok(Ok(found)) = read else { return Vec::new() };
    let mut seen: Vec<Company> = Vec::new();
    for item in found.matches {
        if !seen.iter().any(|company| company.nit == item.company.nit) {
            seen.push(item.company);
        }
    }
    seen.truncate(4);
    seen
}

fn who(subject: &Subject, companies: &[Company], suggested: &[Company]) -> Html {
    let kind = if subject.who == Some(Who::Person) { "Documento" } else { "NIT" };
    let number = html! {
        @match subject.shown_number() {
            Some(number) => (number),
            None => span.muted { "No lo escribiste" },
        }
    };
    let names = html! {
        (subject.name)
        @for name in &subject.other_names { br; (name) }
    };
    let mut rows = vec![(kind, number), ("Nombres", names)];
    if let Some(place) = place_of(companies) {
        rows.push(("Dónde está", html! { (place) }));
    }
    html! {
        section {
            h2 { "A quién se comparó" }
            (ui::facts_lines(rows))
            @if let Some(company) = companies.first() {
                (ui::small_btn(&format!("/suppliers/{}", company.nit), "Ver la empresa"))
            }
        }
        @if !suggested.is_empty() {
            section {
                h2 { "Es una de estas empresas" }
                p.muted { "Elige una y Traza compara también con su NIT." }
                ul {
                    @for company in suggested {
                        li {
                            a href={ "/screening?empresa=" (company.nit) } { (company.name) }
                            ", NIT " (traza_kit::nit::display(&company.nit))
                        }
                    }
                }
            }
        }
        section {
            h2 { "Revisar a alguien más" }
            (ui::small_btn("/screening", "Escribir otro nombre"))
        }
    }
}

/// The way to keep this answer, which is a case about the company.
fn next_step(subject: &Subject, companies: &[Company]) -> Html {
    if subject.who == Some(Who::Person) {
        return html! {};
    }
    let href = match companies.first() {
        Some(company) => {
            format!("/cases/nuevo?tipo=relationship&empresa={}", company.candidate_id)
        }
        None => format!("/suppliers?para=verificar&q={}", step(&subject.name)),
    };
    ui::main_btn(&href, "Abrir un caso de contraparte")
}
