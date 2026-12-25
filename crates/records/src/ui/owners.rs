//! Who owns a company according to someone: the table, what it leaves open and its review.

use serde::Deserialize;
use traza_cases::{Cases, citation::ExtractionReview, ui::Sheet};
use traza_db::Tx;
use traza_kit::{Check, Error, Identifier, Result, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options,
    ui::{self, Choice, Column, Item, Line, cell, num},
};

use super::{
    back, href, inside,
    parties::{self, Listed},
    values::{Judged, judgement, supports},
    words,
};
use crate::{
    chain::Chained,
    declaration::{self, Content, Create, Declaration, Origin, Revise, SourceKind, Voice},
    link::{self, Link, LinkKind},
    ownership::{Directness, Gap, Measure, Party, Summary, Table},
    request,
    slug::Slug,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/documentos/duenos/nueva", new)
        .form("/cases/{case}/documentos/duenos", create)
        .page("/cases/{case}/documentos/duenos/{declaration}", one)
        .form("/cases/{case}/documentos/duenos/{declaration}", review)
        .form("/cases/{case}/documentos/duenos/{declaration}/cambios", revise)
}

/// Said to the team wherever owners are shown.
pub(super) const DECLARED: &str =
    "Es lo que alguien declaró. Traza no consulta ningún registro de dueños.";

/// `33.5` as `33,5 %`.
fn share(text: &str) -> String {
    format!("{} %", text.replace('.', ","))
}

pub(super) fn section(sheet: &Sheet, owners: &[Declaration], caller: &Caller) -> Html {
    let case = &sheet.work.case_id;
    let writes = caller.can("case:write");
    let add = href(case, "duenos/nueva");
    html! {
        section id="duenos" {
            div.row.between {
                h2 { "Dueños declarados" }
                @if writes && !owners.is_empty() { (ui::small_btn(&add, "Registrar dueños")) }
            }
            @if owners.is_empty() {
                p.muted { "Registra quiénes son los dueños de la empresa según un documento, una consulta o lo que ella misma dijo." }
                @if writes { div.row { (ui::btn(&add, "Registrar dueños")) } }
            } @else {
                (ui::items(owners.iter().map(|item| entry(case, item))))
            }
        }
    }
}

fn entry(case: &str, item: &Declaration) -> Item {
    let content = &item.content;
    let summary = &item.summary;
    let missing = direct(summary, None, Measure::Economic).filter(|(_, missing)| *missing != "0");
    let known = match missing {
        Some((declared, missing)) => {
            format!(
                "Se declaró el {}. Falta saber de quién es el {}.",
                share(declared),
                share(missing)
            )
        }
        None if summary.chain_gaps.is_empty() => "Se declaró toda la participación.".into(),
        None => "Se declaró toda, pero faltan los dueños de alguna empresa de la cadena.".into(),
    };
    Item::new(href(case, &format!("duenos/{}", item.declaration_id)), &*content.subject_name)
        .body(known)
        .meta(format!("A la fecha del {}", time::date(content.as_of)))
        .meta(content.provenance.label())
        .aside(words::review(item.review))
}

/// Declared and missing parts of what is held directly of one company.
fn direct<'a>(
    summary: &'a Summary,
    target: Option<&Slug>,
    measure: Measure,
) -> Option<(&'a str, &'a str)> {
    let mut totals = summary.totals.iter();
    let total = totals.find(|total| {
        total.target.as_ref() == target
            && total.directness == Directness::Direct
            && total.measure == measure
    })?;
    Some((&total.declared, &total.undeclared))
}

/// One table per company, the one asked about first, with what each leaves open.
pub(super) fn chart(table: &Table, subject: &str) -> Html {
    let Ok(summary) = table.summary() else { return html! {} };
    let mut owned: Vec<Option<&Slug>> = vec![None];
    for held in &table.holdings {
        let target = held.target.as_ref();
        if !owned.contains(&target) {
            owned.push(target);
        }
    }
    let name = |id: &Slug| table.party(id).map_or("", |party| party.name.as_str());
    html! {
        div.stack {
            @for target in &owned {
                (company(table, &summary, *target, target.map_or(subject, name)))
            }
            @if owned.len() > 1 && !summary.effective.is_empty() { (finals(table, &summary, subject)) }
            @if !summary.chain_gaps.is_empty() {
                section {
                    h3 { "Lo que falta de la cadena" }
                    ul { @for gap in &summary.chain_gaps {
                        li {
                            @match gap.reason {
                                Gap::Incomplete => { "No se sabe si están todos los dueños de " (name(&gap.party_id)) "." }
                                Gap::WithoutHolders => { "No aparece ningún dueño de " (name(&gap.party_id)) "." }
                            }
                        }
                    } }
                }
            }
        }
    }
}

fn company(table: &Table, summary: &Summary, target: Option<&Slug>, name: &str) -> Html {
    let held = |measure: Measure, holder: &Party, directness: Directness| {
        let mut holdings = table.holdings.iter();
        let found = holdings.find(|held| {
            held.target.as_ref() == target
                && held.holder == holder.party_id
                && held.measure == measure
                && held.directness == directness
        });
        found.map(|held| {
            (share(&held.percentage.value().normalize().to_string()), held.note.as_str())
        })
    };
    let mut rows = Vec::new();
    for party in &table.parties {
        for directness in [Directness::Direct, Directness::Indirect] {
            let (economic, voting) = (
                held(Measure::Economic, party, directness),
                held(Measure::Voting, party, directness),
            );
            let Some((_, note)) = economic.as_ref().or(voting.as_ref()) else { continue };
            rows.push(vec![
                cell(html! {
                    strong { (party.name) }
                    small { (identity(party)) @if directness == Directness::Indirect { ", a través de otros" } }
                    @if !note.is_empty() { small { (note) } }
                }),
                num(economic.map(|(share, _)| share)),
                num(voting.map(|(share, _)| share)),
            ]);
        }
    }
    let sums = [Measure::Economic, Measure::Voting].map(|measure| direct(summary, target, measure));
    let [economic, voting] = sums;
    let missing: Vec<_> = [(economic, "de la participación"), (voting, "de los votos")]
        .into_iter()
        .filter_map(|(sum, of)| Some((sum?.1, of)))
        .filter(|(missing, _)| *missing != "0")
        .map(|(missing, of)| format!("el {} {of}", share(missing)))
        .collect();
    let missing = missing.join(" y ");
    let total = |sum: Option<(&str, &str)>| match sum {
        Some((declared, _)) => cell(share(declared)),
        None => cell(""),
    };
    let sum = vec![cell("Suma de los dueños directos"), total(economic), total(voting)];
    html! {
        section {
            // The page already says whose owners the first table lists.
            @if target.is_some() { h3 { "Dueños de " (name) } }
            @if rows.is_empty() {
                p.muted { "No hay ninguna participación registrada." }
            } @else {
                (ui::table([Column::new("Dueño"), Column::num("Participación"), Column::num("Votos")]).rows(rows).footer(sum))
            }
            @if !missing.is_empty() {
                p { (ui::line_with(Line::Missing, &format!("Falta saber de quién es {missing}."))) }
            }
        }
    }
}

fn identity(party: &Party) -> String {
    match (party.identifier_scheme, &party.identifier_value) {
        (Some(scheme), Some(value)) => format!("{} {value}", scheme.label()),
        _ => format!("{}, sin documento", party.kind.label()),
    }
}

/// What each person ends up holding through the whole chain.
fn finals(table: &Table, summary: &Summary, subject: &str) -> Html {
    let rows = |measure: Measure| -> Vec<_> {
        let mut found: Vec<_> = summary
            .effective
            .iter()
            .filter(|item| item.measure == measure)
            .map(|item| {
                let name = table.party(&item.party_id).map_or("", |party| party.name.as_str());
                let part: f64 = item.percentage.parse().unwrap_or_default();
                (name.to_owned(), None, part, share(&item.percentage))
            })
            .collect();
        found.sort_by(|a, b| b.2.total_cmp(&a.2));
        found
    };
    let (economic, voting) = (rows(Measure::Economic), rows(Measure::Voting));
    html! {
        section {
            h3 { "Personas al final de la cadena de " (subject) }
            @if !economic.is_empty() { p.muted { "Participación" } (ui::figure_list(&economic)) }
            @if !voting.is_empty() { p.muted { "Votos" } (ui::figure_list(&voting)) }
            p.muted { "Se calcula multiplicando las participaciones directas que se declararon. Lo que falta no se cuenta." }
        }
    }
}

/// What the form about owners starts with.
struct Start<'a> {
    subject: String,
    as_of: Option<chrono::NaiveDate>,
    provenance: Option<Voice>,
    source: Option<String>,
    citation: &'a str,
    notes: &'a str,
    table: &'a Table,
}

fn editor(
    start: &Start<'_>,
    choices: &[(Link, String)],
    action: &str,
    version: Option<i64>,
) -> Html {
    let other = SourceKind::Citation;
    let sources = choices
        .iter()
        .filter(|(link, _)| link.kind != LinkKind::Extraction)
        .map(|(link, name)| Choice::new(link.token(), name))
        .chain([Choice::new(other.as_str(), other.label())])
        .collect();
    let voice = start.provenance.map_or("", Voice::as_str);
    super::open_form(
        action,
        html! {
            @if let Some(version) = version { (ui::hidden("version", version)) }
            (ui::text("subject", "Empresa").value(&start.subject).max(300))
            (ui::date("as_of", "A qué fecha eran estos los dueños").maybe(start.as_of)
                .between(None::<chrono::NaiveDate>, Some(time::today())))
            (ui::select("source", "De dónde sale", sources).maybe(start.source.as_ref()))
            (ui::radios("provenance", "Quién lo dice", &options!(Voice), voice))
            (ui::text("citation", "En qué parte está").value(start.citation).max(500).optional()
                .hint("La página, la sección o la fuente que consultaste. Hace falta si es un registro oficial u otra fuente."))
            h2 { "Dueños" }
            (parties::editor(start.table))
            (ui::textarea("notes", "Notas").value(start.notes).max(2000).optional())
            (ui::submit(if version.is_some() { "Guardar cambios" } else { "Guardar dueños" }))
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct From {
    solicitud: Option<Identifier>,
}
unchecked!(From);

async fn new(caller: Caller, Path(case): Path<String>, Query(q): Query<From>) -> Out<Page> {
    caller.require("case:write")?;
    let cases = caller.get::<Cases>();
    let (sheet, choices, answer) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let answer = match &q.solicitud {
            Some(id) => Some((request::get(tx, id, None)?.request, request::submission(tx, id)?)),
            None => None,
        };
        Ok((sheet, link::choices(tx, cases, &case, None)?, answer))
    })?;
    let answer = answer.filter(|(request, _)| *request.case_id == *case);
    let blank = Table::default();
    let subject = sheet.work.subject().and_then(|company| company.text("name")).unwrap_or_default();
    let start = match &answer {
        Some((request, sent)) => Start {
            subject: request.recipient.organization.to_string(),
            as_of: sent.ownership_as_of,
            provenance: Some(Voice::Counterparty),
            source: choices
                .iter()
                .find(|(link, _)| link.reference_id == sent.receipt_id)
                .map(|(link, _)| link.token()),
            citation: "",
            notes: "",
            table: sent.ownership.as_ref().unwrap_or(&blank),
        },
        None => Start {
            subject: subject.to_owned(),
            as_of: None,
            provenance: None,
            source: None,
            citation: "",
            notes: "",
            table: &blank,
        },
    };
    let form = editor(&start, &choices, &href(&case, "duenos"), None);
    let page = inside(&sheet, "Registrar dueños").lead(
        "Escribe lo que dice la fuente. Lo que no se sabe se deja sin llenar, y Traza muestra cuánto falta.",
    );
    Ok(page.body(html! { div.narrow { (form) } }))
}

fn content(form: &Listed) -> Result<Content> {
    let required = |field: &str| Error::validation(Some(field.into()), "FIELD_REQUIRED");
    let subject_name = form.subject.clone().ok_or_else(|| required("subject"))?;
    let token = form.source.as_deref().ok_or_else(|| required("source"))?;
    let link = Link::parse(token);
    let kind = match link.as_ref().map(|link| link.kind) {
        Some(LinkKind::Submission) => SourceKind::Submission,
        Some(LinkKind::Document) => SourceKind::Document,
        Some(LinkKind::Evidence) => SourceKind::Evidence,
        None if token == SourceKind::Citation.as_str() => SourceKind::Citation,
        _ => return Err(required("source")),
    };
    let (reference_id, reference_sha256) =
        link.map(|link| (link.reference_id, link.reference_sha256)).unzip();
    let content = Content {
        table: form.table(&subject_name, false)?,
        subject_name,
        as_of: form.as_of.ok_or_else(|| required("as_of"))?,
        provenance: form.provenance.ok_or_else(|| required("provenance"))?,
        source: Origin { kind, reference_id, reference_sha256, citation: form.citation.clone() },
        notes: form.notes.clone(),
    };
    content.check()?;
    Ok(content)
}

async fn create(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Listed>,
) -> Out<Response> {
    let body = Create { case_id: traza_cases::ident(&case)?, content: content(&form)? };
    let saved = caller.write(|tx| declaration::create(tx, caller.get::<Cases>(), &body, &key))?;
    Ok(back(
        &case,
        &format!("duenos/{}", saved.declaration_id),
        "Dueños guardados. Falta que otra persona los revise.",
    ))
}

/// Everything the page of one declaration shows.
struct Opened {
    sheet: Sheet,
    item: Declaration,
    choices: Vec<(Link, String)>,
    history: Vec<Declaration>,
}

fn find(tx: &Tx, case: &str, id: &str) -> Result<Declaration> {
    let found = declaration::get(tx, id, None)?;
    if *found.case_id == *case { Ok(found) } else { Err(Declaration::missing()) }
}

async fn one(caller: Caller, Path((case, id)): Path<(String, String)>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let opened = caller.read(|tx| {
        Ok(Opened {
            sheet: Sheet::open(tx, &case, cases)?,
            item: find(tx, &case, &id)?,
            choices: link::choices(tx, cases, &case, None)?,
            history: declaration::history(tx, &id, None, 50)?.items,
        })
    })?;
    let (item, content) = (&opened.item, &opened.item.content);
    let page = inside(&opened.sheet, format!("Dueños de {}", content.subject_name)).lead(format!(
        "{}, a la fecha del {}.",
        content.provenance.label(),
        time::date(content.as_of)
    ));
    let start = Start {
        subject: content.subject_name.to_string(),
        as_of: Some(content.as_of),
        provenance: Some(content.provenance),
        source: match content.source.link() {
            Some(link) => Some(link.token()),
            None => Some(SourceKind::Citation.as_str().into()),
        },
        citation: &content.source.citation,
        notes: &content.notes,
        table: &content.table,
    };
    let path = href(&case, &format!("duenos/{id}"));
    Ok(page.body(html! {
        div.split {
            div.stack {
                (chart(&content.table, &content.subject_name))
                p.muted { (DECLARED) }
                (standing(&opened))
                @if caller.can("case:review") { (reviewer(&opened, &caller, &path)) }
                @if caller.can("case:write") {
                    (ui::more("Cambiar lo declarado", html! {
                        div.stack {
                            p.muted { "Los cambios quedan en el historial y otra persona vuelve a revisarlos." }
                            (editor(&start, &opened.choices, &format!("{path}/cambios"), Some(item.revision)))
                        }
                    }))
                }
            }
            aside.stack { (details(&opened)) (past(&opened)) }
        }
    }))
}

fn standing(opened: &Opened) -> Html {
    let item = &opened.item;
    html! {
        section {
            h2 { "Revisión" }
            div.row { (words::review(item.review)) (words::corroboration(item.corroboration)) }
            @if item.review == ExtractionReview::Unreviewed && item.rationale.is_empty() {
                p.muted { "Nadie más ha comparado esta lista con su fuente." }
            } @else {
                p { (item.rationale) }
                p.muted { (opened.sheet.names.of(&item.updated_by)) ", " (time::moment(item.updated_at)) }
            }
            @if !item.links.is_empty() { h3 { "Evidencia que se comparó" } (supports(&item.links, &opened.choices)) }
        }
    }
}

fn reviewer(opened: &Opened, caller: &Caller, path: &str) -> Html {
    let item = &opened.item;
    let mine = *item.recorded_by == *caller.viewer.principal;
    let current = (item.review, item.corroboration, &*item.links);
    // The source that says it cannot also be what confirms it.
    let itself = item.content.source.link();
    let mut choices = opened.choices.clone();
    choices.retain(|(link, _)| Some(link) != itself.as_ref());
    let form = ui::form(
        path,
        html! {
            (ui::hidden("expected", item.revision))
            (judgement("¿La lista dice lo mismo que su fuente?", &choices, current, mine))
            (ui::submit("Guardar revisión"))
        },
    );
    if mine {
        return html! {
            section {
                p { "Tú la registraste, así que otra persona tiene que confirmarla." }
                (ui::more("Rechazarla o decir que falta información", form))
            }
        };
    }
    html! { section { h2 { "Revisar esta declaración" } (form) } }
}

fn details(opened: &Opened) -> Html {
    let (item, source) = (&opened.item, &opened.item.content.source);
    let named = source.link().map(|link| {
        let known = opened.choices.iter().find(|(choice, _)| *choice == link);
        known.map_or("La fuente cambió o se eliminó después", |(_, name)| name.as_str()).to_owned()
    });
    let persons = item.summary.natural_persons as i64;
    let notes = &item.content.notes;
    let mut rows = vec![
        (
            "De dónde sale",
            html! {
                @if let Some(name) = &named { (name) }
                @if !source.citation.is_empty() { small { (source.citation) } }
            },
        ),
        ("Quién lo dice", html! { (item.content.provenance.label()) }),
        ("La registró", html! { (opened.sheet.names.of(&item.recorded_by)) }),
        ("Personas en la lista", html! { (fmt::int(persons)) }),
    ];
    if !notes.is_empty() {
        rows.push(("Notas", html! { (notes) }));
    }
    html! { section { h2 { "Procedencia" } (ui::facts(rows)) } }
}

fn past(opened: &Opened) -> Html {
    let entries: Vec<_> = opened
        .history
        .iter()
        .enumerate()
        .map(|(index, item)| {
            let who = opened.sheet.names.of(&item.updated_by);
            let what = match opened.history.get(index + 1) {
                None => format!("{who} la registró"),
                Some(prior) if prior.content != item.content => format!("{who} cambió la lista"),
                Some(_) => format!("{who} la revisó. {}", item.review.label()),
            };
            let why = (!item.rationale.is_empty()).then(|| html! { (item.rationale) });
            (item.updated_at, html! { (what) }, why)
        })
        .collect();
    html! { section { h2 { "Historial" } (ui::history(&entries)) } }
}

async fn review(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Judged>,
) -> Out<Response> {
    let body = form.judgement()?;
    caller.write(|tx| {
        find(tx, &case, &id)?;
        declaration::review(tx, caller.get::<Cases>(), &id, &body, &key)
    })?;
    Ok(back(&case, &format!("duenos/{id}"), "Revisión guardada"))
}

async fn revise(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Listed>,
) -> Out<Response> {
    let version = || Error::validation(Some("version".into()), "FIELD_REQUIRED");
    let expected_revision = form.version.ok_or_else(version)?;
    let body = Revise { expected_revision, content: content(&form)? };
    caller.write(|tx| {
        find(tx, &case, &id)?;
        declaration::revise(tx, caller.get::<Cases>(), &id, &body, &key)
    })?;
    Ok(back(
        &case,
        &format!("duenos/{id}"),
        "Cambios guardados. Otra persona tiene que revisarlos.",
    ))
}
