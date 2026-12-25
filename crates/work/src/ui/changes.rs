//! What the watches found: the changes that wait for somebody, and each one with what the lists
//! said before and what they say now.

use serde::Deserialize;
use traza_cases::{
    Cases,
    ui::href,
    work::{Evidence, Revision},
};
use traza_db::{Names, Person, Tx};
use traza_kit::{
    Identifier, Result, Str, choice,
    text::{capital, together},
    unchecked,
};
use traza_market::lists;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Column, Item, Line, Mark},
};

use super::{CHANGES, inner, listing, messages, people, watches, words};
use crate::{
    change::{self, Change, Command, State, history},
    compare::Kind,
    portfolio::Short,
    said::company,
    store::{READ, WRITE},
    webhook::{self, delivery::Delivery},
};

const EACH: usize = 25;
/// What one page shows of the life of a change.
const HISTORY: usize = 50;

pub fn routes() -> Routes {
    Routes::new()
        .page(CHANGES.0, inbox)
        .page("/changes/{change}", one)
        .form("/changes/{change}", decide)
}

fn place(id: &str) -> String {
    format!("/changes/{id}")
}

choice! {
    enum Shown {
        Closed = "revisados" => "Revisados",
        All = "todos" => "Todos",
    }
}

choice! {
    enum Whose {
        Mine = "mios" => "Solo los que están a mi cargo",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    ver: Option<Shown>,
    de: Option<Whose>,
    #[serde(default)]
    cursor: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    version: i64,
    state: State,
    owner: Short,
    receipt: Str<1, 2000>,
}
unchecked!(Asked, Decision);

/// A change as people read it.
pub struct Told {
    pub change: Change,
    pub company: String,
    /// What is different, what somebody has to look at first.
    pub news: Vec<String>,
}

/// What a list was called in the first of these versions of the case that has it.
fn name_of(works: &[&Revision], identity: &str) -> String {
    let label = works.iter().find_map(|work| {
        let from = |id: &Identifier| {
            work.evidence(id).is_some_and(|item| *item.source_identity == *identity)
        };
        let check = work.content.checks.iter().find(|check| check.evidence_ids.iter().any(from))?;
        Some(check.label.to_string())
    });
    let official = || lists::list(identity.rsplit(':').next()?).map(|list| list.name().to_owned());
    label.or_else(official).unwrap_or_else(|| "una lista que ya no se usa".into())
}

/// The lists that a change is about, each with what is different in it.
struct Part<'a> {
    identity: &'a str,
    name: String,
    added: usize,
    changed: usize,
    removed: usize,
    /// Why it cannot be compared, when that is so.
    unknown: Option<Unknown>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Unknown {
    Started,
    Stopped,
    OtherQuestion,
    NoAnswer,
}

/// How many of these records belong to a list. A record carries the identity of its list.
fn within(keys: &[String], identity: &str) -> usize {
    let own = |key: &&String| key.strip_prefix(identity).is_some_and(|rest| rest.starts_with(':'));
    keys.iter().filter(own).count()
}

fn parts<'a>(change: &'a Change, works: &[&Revision]) -> Vec<Part<'a>> {
    let find = |all: &'a [crate::refresh::Collection], identity: &str| {
        all.iter().find(|item| item.source_identity == identity)
    };
    let (before, after) = (&change.before.collections, &change.after.collections);
    let mut identities: Vec<&str> =
        before.iter().chain(after).map(|item| item.source_identity.as_str()).collect();
    identities.sort_unstable();
    identities.dedup();
    let difference = &change.difference;
    let part = |identity: &'a str| {
        let missing = difference.unknown.iter().any(|key| key.starts_with(identity));
        let unknown = missing.then(|| match (find(before, identity), find(after, identity)) {
            (None, _) => Unknown::Started,
            (_, None) => Unknown::Stopped,
            (Some(old), Some(new)) if old.comparison_key != new.comparison_key => {
                Unknown::OtherQuestion
            }
            _ => Unknown::NoAnswer,
        });
        Part {
            identity,
            name: name_of(works, identity),
            added: within(&difference.added, identity),
            changed: within(&difference.changed, identity),
            removed: within(&difference.removed, identity),
            unknown,
        }
    };
    let mut parts: Vec<Part> = identities.into_iter().map(part).collect();
    parts.retain(|part| part.added + part.changed + part.removed > 0 || part.unknown.is_some());
    parts.sort_by_key(|part| (part.added == 0, part.removed == 0, part.changed == 0));
    parts
}

impl Told {
    fn new(tx: &Tx, cases: &Cases, change: Change) -> Result<Self> {
        let after = cases.get(tx, &change.case_id, Some(change.after.case_revision))?;
        let before = cases.get(tx, &change.case_id, Some(change.before.case_revision))?;
        let news = news(&change, &parts(&change, &[&after, &before]));
        Ok(Self { change, company: company(&after), news })
    }
}

/// What is different, in sentences without their final dot.
fn news(change: &Change, parts: &[Part]) -> Vec<String> {
    let names = |has: &dyn Fn(&Part) -> bool| {
        let names: Vec<&str> =
            parts.iter().filter(|part| has(part)).map(|part| part.name.as_str()).collect();
        (!names.is_empty()).then(|| together(&names, "y"))
    };
    let mut news = Vec::new();
    let mut say = |text: &str, has: &dyn Fn(&Part) -> bool| {
        news.extend(names(has).map(|names| format!("{text} {names}")));
    };
    say("Posible coincidencia nueva en", &|part| part.added > 0);
    say("Se quitó una coincidencia de", &|part| part.removed > 0);
    say("Cambió la coincidencia de", &|part| part.changed > 0);
    if change.difference.kind != Kind::Evidence {
        say("Se empezó a consultar", &|part| part.unknown == Some(Unknown::Started));
        say("Se dejó de consultar", &|part| part.unknown == Some(Unknown::Stopped));
        say("Se busca de otra forma en", &|part| part.unknown == Some(Unknown::OtherQuestion));
    }
    if change.difference.kind == Kind::Policy {
        news.push("Cambió la política del caso".into());
    }
    news
}

/// Changes with what each one is about.
pub fn told(
    tx: &Tx,
    cases: &Cases,
    changes: impl IntoIterator<Item = Change>,
) -> Result<Vec<Told>> {
    changes.into_iter().map(|change| Told::new(tx, cases, change)).collect()
}

fn state(state: State) -> Html {
    let mark = if state == State::Open { Mark::Due } else { Mark::Full };
    ui::mark(mark, state.label())
}

/// A list of changes. `named` says of which company each one is, where there are several.
pub fn items(all: &[Told], names: &Names, named: bool) -> Html {
    ui::items(all.iter().map(|told| {
        let (change, said) = (&told.change, told.news.join(". "));
        let item = if named {
            Item::new(place(&change.change_id), &told.company).body(said)
        } else {
            Item::new(place(&change.change_id), said)
        };
        item.meta(words::moment(change.after.observed_at))
            .meta(html! { "A cargo de " (names.of(&change.owner)) })
            .aside(state(change.state))
    }))
}

async fn inbox(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let filter = history::Filter {
        state: match asked.ver {
            None => Some(State::Open),
            Some(Shown::Closed) => Some(State::Acknowledged),
            Some(Shown::All) => None,
        },
        owner: if asked.de.is_some() { &caller.viewer.principal } else { "" },
        case: "",
    };
    Ok(caller.read(|tx| {
        let page = history::inbox(tx, &filter, &asked.cursor, EACH)?;
        let found = told(tx, cases, page.items)?;
        let names = tx.names()?;
        let shown = [(None, "Por revisar".to_owned())]
            .into_iter()
            .chain(Shown::ALL.iter().map(|shown| (Some(shown.as_str()), shown.label().to_owned())));
        let whose = [(None, "De todo el equipo".to_owned())]
            .into_iter()
            .chain(Whose::ALL.iter().map(|whose| (Some(whose.as_str()), whose.label().to_owned())));
        let body = html! {
            div.row.between {
                (ui::chips("ver", asked.ver.map(Shown::as_str), &shown.collect::<Vec<_>>()))
                (ui::chips("de", asked.de.map(Whose::as_str), &whose.collect::<Vec<_>>()))
            }
            @if found.is_empty() { (nothing(&asked)) }
            @else { section { h2.sr { "Cambios encontrados" } (items(&found, &names, true)) } }
            (ui::pager(page.next_cursor.as_deref()))
        };
        listing(tx, "Cambios", body)
    })?)
}

fn nothing(asked: &Asked) -> Html {
    let watch = ui::btn("/work/seguimientos", "Ver las empresas vigiladas");
    if asked.ver.is_none() {
        ui::empty(
            "Nada por revisar",
            "Cuando las listas digan algo distinto de una empresa vigilada, aparece aquí.",
            watch,
        )
    } else {
        ui::empty("Todavía no hay ninguno", "Aquí queda lo que decidiste sobre cada cambio.", watch)
    }
}

/// Everything that the page of a change draws.
struct Sheet {
    told: Told,
    before: Revision,
    after: Revision,
    entries: Vec<history::Entry>,
    /// Messages about it, for whoever may read them.
    sent: Vec<Delivery>,
    others: Vec<Revision>,
    watch: Option<String>,
    names: Names,
    people: Vec<Person>,
}

impl Sheet {
    fn open(tx: &Tx, cases: &Cases, id: &str) -> Result<Self> {
        let change = change::get(tx, id)?;
        let version = |revision| cases.get(tx, &change.case_id, Some(revision));
        let after = version(change.after.case_revision)?;
        Ok(Self {
            before: version(change.before.case_revision)?,
            entries: history::of_change(tx, id, "", HISTORY)?.items,
            sent: if tx.can(webhook::MANAGE) {
                webhook::delivery::of_change(tx, id, "", HISTORY)?
            } else {
                Vec::new()
            },
            others: others(tx, cases, &after)?,
            // A person may lose access to nothing between both, so a missing one is an old one.
            watch: crate::watch::get(tx, &change.watch_id).ok().map(|watch| watch.watch_id),
            names: tx.names()?,
            people: tx.people()?,
            told: Told::new(tx, cases, change)?,
            after,
        })
    }
}

/// Other cases about the same company, which the change also touches.
fn others(tx: &Tx, cases: &Cases, work: &Revision) -> Result<Vec<Revision>> {
    let company = work.subject().and_then(|item| Identifier::new(&*item.source_identity).ok());
    let Some(company) = company else { return Ok(Vec::new()) };
    let found = traza_cases::cases_about(tx, &[company])?;
    let others = found.into_iter().map(|(_, case)| case).filter(|case| **case != *work.case_id);
    others.take(HISTORY).map(|case| cases.get(tx, &case, None)).collect()
}

async fn one(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let sheet = caller.read(|tx| Sheet::open(tx, cases, &id))?;
    let change = &sheet.told.change;
    let parts = parts(change, &[&sheet.after, &sheet.before]);
    Ok(inner(sheet.told.company.as_str(), CHANGES)
        .lead(format!("{}.", sheet.told.news.join(". ")))
        .actions(html! {
            (ui::btn(&href(&change.case_id, "verificaciones"), "Abrir el caso"))
            @if let Some(watch) = &sheet.watch { (ui::btn(&watches::place(watch), "Ver cómo se vigila")) }
        })
        .body(html! {
            (ui::facts([
                ("Estado", state(change.state)),
                ("A cargo de", html! { (sheet.names.of(&change.owner)) }),
                ("Encontrado", words::moment(change.after.observed_at)),
                ("Lectura anterior", words::moment(change.before.observed_at)),
            ]))
            @if let Some(receipt) = &change.receipt {
                section {
                    h2 { @if change.state == State::Open { "Por qué sigue por revisar" } @else { "Qué se decidió" } }
                    p { (receipt) }
                }
            }
            @for part in &parts { (compared(cases, &sheet, part)) }
            @if caller.can(WRITE) { (decision(&sheet)) }
            @if !sheet.others.is_empty() { (touched(&sheet.others)) }
            (life(&sheet))
            @if !sheet.sent.is_empty() { (messages::sent(&sheet.sent)) }
        }))
}

/// One list before and after, as each version of the case kept it.
fn compared(cases: &Cases, sheet: &Sheet, part: &Part) -> Html {
    let find = |work: &Revision| {
        work.evidence.iter().find(|item| *item.source_identity == *part.identity).cloned()
    };
    let (before, after) = (find(&sheet.before), find(&sheet.after));
    let side = |title: &str, item: &Option<Evidence>| {
        html! {
            div.stack.tight {
                h3 { (title) }
                @match item {
                    Some(item) => {
                        p { "Leída " (words::moment(item.observed_at)) }
                        @if let Some(drawn) = cases.show(item) { (drawn) }
                    },
                    None => p { (ui::line_with(Line::Missing, "Esta lista no se consultaba")) },
                }
            }
        }
    };
    html! {
        section {
            h2 { (capital(&part.name)) }
            @if part.unknown == Some(Unknown::NoAnswer) {
                p { "La lista no respondió completa, así que lo que falta puede seguir ahí." }
            }
            div.cols { (side("Antes", &before)) (side("Ahora", &after)) }
        }
    }
}

fn decision(sheet: &Sheet) -> Html {
    let change = &sheet.told.change;
    let open = change.state == State::Open;
    let (title, what) = if open {
        ("Decide qué hacer", "Qué miraste y qué decidiste")
    } else {
        ("Volver a mirarlo", "Por qué hay que mirarlo otra vez")
    };
    html! {
        section.narrow {
            h2 { (title) }
            (ui::guarded_form(&place(&change.change_id), html! {
                (ui::hidden("version", change.version))
                (ui::textarea("receipt", what).max(2000))
                (ui::select("owner", "A cargo de", people(&sheet.people)).value(&change.owner))
                div.row {
                    @if open {
                        button.btn.main type="submit" name="state" value=(State::Acknowledged) { "Marcar como revisado" }
                        button.btn type="submit" name="state" value=(State::Open) { "Guardar y dejar por revisar" }
                    } @else {
                        button.btn type="submit" name="state" value=(State::Open) { "Dejar por revisar" }
                    }
                }
            }))
        }
    }
}

fn touched(others: &[Revision]) -> Html {
    let columns = [Column::new("Caso"), Column::new("Estado")];
    let rows = others.iter().map(|work| {
        vec![
            ui::cell(html! { a href=(href(&work.case_id, "")) { (work.title) } }),
            ui::cell(traza_cases::ui::words::status(work)),
        ]
    });
    html! {
        section {
            h2 { "Otros casos de la misma empresa" }
            (ui::table(columns).label("Otros casos de la misma empresa").rows(rows))
        }
    }
}

fn life(sheet: &Sheet) -> Html {
    let entries = sheet.entries.iter().filter_map(|entry| {
        // The program is what finds a change, whoever asked for that reading.
        let reviewed = entry.event == history::Happened::Reviewed;
        let who = entry.principal_id.as_deref().filter(|_| reviewed).map(|id| sheet.names.of(id));
        let title = match entry.event {
            history::Happened::Reviewed if entry.state == State::Open => "Quedó por revisar",
            event => event.label(),
        };
        let title = html! { (title) @if let Some(who) = who { ", por " (who) } };
        let note = entry.receipt.as_ref().map(|note| html! { (note) });
        Some((entry.recorded_at?, title, note))
    });
    let entries: Vec<_> = entries.collect();
    html! { section { h2 { "Historia" } (ui::history(&entries)) } }
}

async fn decide(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Decision>,
) -> Out<Response> {
    let closes = form.state == State::Acknowledged;
    let body = Command {
        expected_version: form.version,
        state: form.state,
        owner: form.owner,
        receipt: form.receipt,
    };
    caller.write(|tx| {
        tx.require(READ)?;
        change::command(tx, &id, &body, &key)
    })?;
    let said = if closes { "Cambio revisado" } else { "Queda por revisar" };
    Ok(redirect_with(place(&id), said))
}
