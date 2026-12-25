//! Whether a company or a person is on an official list, and how sure that is.

use std::time::Duration;

use serde::Deserialize;
use traza_db::Key;
use traza_kit::{At, Error, Result, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect,
    ui::{self, Cell, Column, Origin, Section, Tone, cell},
};

use super::{
    lists::{gaps, record, result},
    parts::{EXTRA, outside, step},
};
use crate::{
    companies::{Asked, Company, describe, known, place_of},
    lists::{
        self, Answer, LISTS, Reach, Record, Screened, State, Subject, Who, check_case, unread,
    },
    names::{Likeness, Name},
    portal::refused,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/screening", page)
        .form("/screening", check)
        .form("/cases/{case}/listas", in_case)
        .page("/w/{workspace}/findings/{case}", old_finding)
}

/// Patience for lists that have to be read from their source.
const PATIENCE: Duration = Duration::from_secs(40);

/// Official searches that only a person can do, with what they add.
const BY_HAND: [(&str, &str, &str); 4] = [
    (
        "Antecedentes disciplinarios, Procuraduría",
        "https://www.procuraduria.gov.co/pages/certificado-antecedentes.aspx",
        "Entrega un certificado con el número de documento o el NIT.",
    ),
    (
        "Boletín de responsables fiscales, Contraloría",
        "https://cfiscal.contraloria.gov.co/reportes/consultaboletinestrimestrales.aspx",
        "Trae el boletín vigente, que cambia cada tres meses.",
    ),
    (
        "Procesos judiciales, Rama Judicial",
        "https://consultaprocesos.ramajudicial.gov.co/Procesos/Index",
        "Busca demandas y procesos por nombre o número de radicado.",
    ),
    (
        "Registro mercantil, RUES",
        "https://www.rues.org.co/",
        "Dice si la empresa sigue registrada y quién la representa.",
    ),
];

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Address {
    /// A company of the directory, by its number or by one of its descriptions.
    empresa: Option<Str<0, 160>>,
    q: Option<Str<0, 160>>,
    /// The previous application wrote these.
    candidate: Option<Str<0, 160>>,
    entity: Option<Str<0, 160>>,
    tab: Option<Str<0, 40>>,
}
unchecked!(Address);

async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Page> {
    caller.require("entity:read")?;
    let company = [address.empresa, address.candidate, address.entity];
    let Some(id) = company.into_iter().flatten().find(|id| !id.is_empty()) else {
        let name = address.q.unwrap_or_default();
        return Ok(start(&caller, &name, "", html! {})?);
    };
    let nit = known::nit_of(&caller.app, &id).await?;
    let companies = describe(&caller.app, &nit).await?.companies;
    let Some(subject) = Subject::company(&companies) else {
        return Ok(start(&caller, "", &nit, unknown_number())?);
    };
    Ok(answer(&caller, subject, &companies, html! {}).await?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Written {
    #[serde(default)]
    nombre: Str<0, 160>,
    #[serde(default)]
    numero: Str<0, 40>,
}
unchecked!(Written);

/// The answer comes back to the form, so that a name never stays in an address.
async fn check(caller: Caller, Form(_, form): Form<Written>) -> Out<Page> {
    caller.require("entity:read")?;
    let (mut name, mut number) = (form.nombre.as_str(), form.numero.as_str());
    if number.is_empty() && !name.chars().any(char::is_alphabetic) {
        (name, number) = ("", name);
    }
    if name.is_empty() {
        let (subject, companies) = by_number(&caller, number).await?;
        return Ok(answer(&caller, subject, &companies, html! {}).await?);
    }
    let mut subject = Subject::parse(name, Some(number)).map_err(|error: Error| {
        let field = if error.field() == Some("number") { "numero" } else { "nombre" };
        error.on(field)
    })?;
    let mut companies = Vec::new();
    let mut doubt = html! {};
    if let Some(nit) = subject.number.clone().filter(|_| subject.who == Some(Who::Company)) {
        companies = describe(&caller.app, &nit).await?.companies;
        if let Some(known) = Subject::company(&companies) {
            doubt = other_name(name, &known);
            subject.other_names = std::iter::once(known.name).chain(known.other_names).collect();
        }
    }
    Ok(answer(&caller, subject, &companies, doubt).await?)
}

/// The company behind a number, when nobody wrote a name.
async fn by_number(caller: &Caller, number: &str) -> Result<(Subject, Vec<Company>)> {
    let nit = match Asked::parse(number) {
        Ok(Asked::Nit(nit)) => nit,
        _ if number.is_empty() => return Err(refused("SCREENING_SUBJECT_REQUIRED", "nombre")),
        Err(error) if error.is("DIRECTORY_DV_INVALID") => return Err(error.on("numero")),
        // Any other number belongs to a person.
        _ => return Err(refused("SCREENING_PERSON_NAME_REQUIRED", "nombre")),
    };
    let companies = describe(&caller.app, &nit).await?.companies;
    let subject = Subject::company(&companies)
        .ok_or_else(|| refused("SCREENING_NUMBER_UNKNOWN", "nombre"))?;
    Ok((subject, companies))
}

/// Warns when the number that was written belongs to somebody with another name.
fn other_name(name: &str, known: &Subject) -> Html {
    let asked = Name::new(name);
    let alike = std::iter::once(&known.name).chain(&known.other_names).any(|other| {
        matches!(
            asked.compare(&Name::new(other)),
            Some(Likeness::Same | Likeness::OtherForm(..) | Likeness::OtherOrder)
        )
    });
    if alike {
        return html! {};
    }
    ui::note(
        Tone::Warn,
        "Ese NIT aparece con otro nombre",
        html! {
            "En los directorios públicos es de " strong { (known.name) }
            ". Traza comparó los dos nombres. Confirma cuál es el correcto."
        },
    )
}

fn unknown_number() -> Html {
    ui::note(
        Tone::Warn,
        "Ese NIT no aparece en los directorios",
        "Escribe también el nombre para poder comparar con todas las listas.",
    )
}

/// Either field is enough for a company, so neither asks to be filled.
fn form(name: &str, number: &str) -> Html {
    html! {
        form.fields method="post" action="/screening" role="search" {
            input type="hidden" name="_key" value=(Key::random().as_str());
            (ui::text("nombre", "Nombre o razón social").value(name).max(160).optional()
                .placeholder("Como aparece en su certificado"))
            (ui::text("numero", "NIT o cédula").value(number).max(40).optional()
                .hint("De una empresa basta con el NIT. De una persona escribe también el nombre."))
            (ui::submit("Revisar en las listas"))
        }
    }
}

/// The question, and what will be asked before asking it.
fn start(caller: &Caller, name: &str, number: &str, problem: Html) -> Result<Page> {
    let held = lists::held(&caller.app)?;
    let columns =
        [Column::new("Lista"), Column::new("Quién aparece en ella"), Column::new("Copia en Traza")];
    let rows = held.iter().map(|(list, copy)| {
        let state = match copy {
            _ if list.only_people() => html! { "Se pregunta por cada persona" },
            Some(copy) => html! {
                (fmt::count(copy.records, "registro", "registros"))
                small { "Leída el " (time::moment(copy.read_at)) }
            },
            None => html! { "Se lee cuando la consultas" },
        };
        vec![
            cell(html! { (outside(list.page, list.name())) small { (list.publisher) } }),
            cell(list.about),
            cell(state),
        ]
    });
    Ok(Page::new("Revisar en listas oficiales", Section::Screening)
        .lead("Mira si una empresa o una persona aparece en listas de sanciones y multas antes de hacer negocios con ella.")
        .body(html! {
            (problem)
            div.split {
                div.stack {
                    section { (form(name, number)) }
                    section {
                        h2 { "Listas que se consultan" }
                        (ui::table(columns).rows(rows))
                    }
                }
                aside.stack {
                    section {
                        h2 { "Qué pasa con el nombre" }
                        p { "Traza copia las listas completas y compara aquí, así que el nombre no sale de esta instalación. Solo la lista de la Procuraduría se pregunta por persona." }
                        p { "La consulta no queda guardada. Para conservarla, abre un caso." }
                    }
                    (by_hand())
                }
            }
        }))
}

fn by_hand() -> Html {
    html! {
        section {
            h2 { "Lo que debes consultar tú" }
            p.muted { "Estas páginas piden una verificación humana, así que Traza no las lee." }
            ul {
                @for (name, page, about) in BY_HAND { li { (outside(page, name)) ". " (about) } }
            }
        }
    }
}

async fn answer(
    caller: &Caller,
    subject: Subject,
    companies: &[Company],
    doubt: Html,
) -> Result<Page> {
    let every: Vec<_> = LISTS.iter().collect();
    lists::ready(&caller.app, &every, PATIENCE).await;
    let screened = lists::screen(&caller.app, &subject).await?;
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
    html! { (ui::table(columns).rows(answers.iter().map(|answer| row(answer)))) }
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
                small { "No se pudo renovar. " (trouble.message) }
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

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InCase {
    revision: i64,
}
unchecked!(InCase);

/// The same check inside a case, which keeps the answers as evidence.
async fn in_case(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<InCase>,
) -> Out<Response> {
    check_case(&caller, &case, form.revision, &key, Reach::All).await?;
    Ok(traza_cases::ui::back(&case, "verificaciones", "Listas consultadas"))
}

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Finding {
    revision: Option<i64>,
    check: Option<Str<1, 160>>,
}
unchecked!(Finding);

/// A finding used to have its own page. It is now a check of its case.
async fn old_finding(
    caller: Caller,
    Path((_, case)): Path<(String, String)>,
    Query(finding): Query<Finding>,
) -> Out<Response> {
    caller.require("case:read")?;
    let check = finding.check.map(|check| format!("#{}", step(&check))).unwrap_or_default();
    Ok(redirect(format!("/cases/{}/verificaciones{check}", step(&case))))
}
