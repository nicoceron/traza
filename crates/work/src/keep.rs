//! What leaves with a workspace: the companies it watches, what changed about them, its reviews of
//! many at once, its portfolios and what its people follow.

use std::collections::HashMap;

use traza_cases::{Cases, keep::shown};
use traza_db::{Names, Tx};
use traza_kit::{At, Result, time};
use traza_market::portal;
use traza_web::{App, Keeper, Keepsake, Listing};

use crate::{
    batch::{self, Recent},
    change::{State, history},
    follow::{
        self, Thing,
        news::{Filter, News},
    },
    portfolio::{self, Portfolio},
    store::READ,
    ui::{Told, told, words},
    watch::{self, Watch},
};

/// Read at a time.
const SOME: usize = 100;
/// Watches of a workspace.
const MOST: usize = 5_000;

const BATCH: &[&str] =
    &["Revisión", "Empezó", "Empresas", "Revisadas", "Sin poder revisar", "Estado"];
const WATCH: &[&str] = &["Empresa", "Traza la lee", "Estado", "Última lectura", "A cargo de"];
const CHANGE: &[&str] = &[
    "Empresa",
    "Qué cambió",
    "Encontrado el",
    "Estado",
    "A cargo de",
    "Qué se decidió",
    "Lo revisó",
    "Revisado el",
];
const MEMBER: &[&str] =
    &["Portafolio", "Empresa", "Qué es para ustedes", "A cargo de", "Próxima revisión", "Grupos"];
const THING: &[&str] = &["Qué", "Tipo", "Detalle", "Quién lo sigue", "Última mirada"];
const NEW: &[&str] = &[
    "De qué",
    "Encontrada el",
    "Qué pasó",
    "Sobre qué",
    "Detalle",
    "Decía antes",
    "Dice ahora",
    "Tabla",
];

pub struct Kept;

fn batches(tx: &Tx) -> Result<Vec<Recent>> {
    let (mut all, mut before) = (Vec::new(), None);
    loop {
        let (some, next) = batch::recent(tx, before, SOME)?;
        all.extend(some);
        if next.is_none() {
            return Ok(all);
        }
        before = next;
    }
}

fn changes(tx: &Tx, cases: &Cases) -> Result<Vec<Told>> {
    let (mut all, mut cursor) = (Vec::new(), String::new());
    loop {
        let page = history::inbox(tx, &history::Filter::default(), &cursor, SOME)?;
        all.extend(told(tx, cases, page.items)?);
        match page.next_cursor {
            Some(next) => cursor = next,
            None => return Ok(all),
        }
    }
}

fn news(tx: &Tx, made: bool) -> Result<Vec<News>> {
    let filter = Filter { made, ..Filter::default() };
    let mut all = Vec::new();
    loop {
        let some = filter.list(tx, all.len(), SOME)?;
        let last = some.len() < SOME;
        all.extend(some);
        if last {
            return Ok(all);
        }
    }
}

impl Keeper for Kept {
    fn names(&self, app: &App, tx: &Tx) -> Result<Vec<Keepsake>> {
        let things = follow::things(tx, follow::made(app))?.into_iter();
        let mut names: Vec<Keepsake> = things
            .map(|thing| Keepsake::page(follow::href(&thing.thing_id), thing.title))
            .collect();
        if !tx.can(READ) {
            return Ok(names);
        }
        for batch in batches(tx)? {
            let place = format!("/work/lotes/{}", batch.batch_id);
            let file = format!("{}.xlsx", batch.title);
            names.push(Keepsake::file(format!("{place}/descargar"), file));
            names.push(Keepsake::page(place, batch.title));
        }
        names.extend(portfolio::all(tx)?.into_iter().map(|item| {
            let place = format!("/work/portafolios/{}", item.portfolio_id);
            Keepsake::page(place, item.content.title.as_str())
        }));
        names.extend(watch::board(tx, MOST)?.into_iter().map(|item| {
            let place = format!("/work/seguimientos/{}", item.watch_id);
            Keepsake::page(place, item.content.title.as_str())
        }));
        names.extend(changes(tx, app.get::<Cases>())?.into_iter().map(|told| {
            let day = time::date(told.change.created_at.local_date());
            let place = format!("/changes/{}", told.change.change_id);
            Keepsake::page(place, format!("{}, {day}", told.company))
        }));
        Ok(names)
    }

    fn lists(&self, app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let people = tx.names()?;
        let made = follow::made(app);
        let things = follow::things(tx, made)?;
        let things = things.iter().map(|item| thing(item, &people)).collect();
        let found = news(tx, made)?.iter().map(new).collect();
        let mut lists = vec![
            Listing {
                name: "cosas que se siguen",
                one: "cosa que se sigue",
                columns: THING,
                rows: things,
            },
            Listing { name: "novedades", one: "novedad", columns: NEW, rows: found },
        ];
        if !tx.can(READ) {
            return Ok(lists);
        }
        let cases: HashMap<String, String> = shown(tx)?.into_iter().collect();
        let watched = watch::board(tx, MOST)?;
        let watched = watched.iter().map(|item| watch(item, &people)).collect();
        let changed = changes(tx, app.get::<Cases>())?;
        let changed = changed.iter().map(|told| change(told, &people)).collect();
        let reviews = batches(tx)?.iter().map(review).collect();
        let members = portfolio::all(tx)?;
        let members = members.iter().flat_map(|item| members_of(item, &cases, &people)).collect();
        lists.extend([
            Listing {
                name: "empresas vigiladas",
                one: "empresa vigilada",
                columns: WATCH,
                rows: watched,
            },
            Listing { name: "cambios", one: "cambio", columns: CHANGE, rows: changed },
            Listing { name: "revisiones", one: "revisión", columns: BATCH, rows: reviews },
            Listing {
                name: "empresas en portafolios",
                one: "empresa en portafolios",
                columns: MEMBER,
                rows: members,
            },
        ]);
        Ok(lists)
    }
}

fn day(at: Option<At>) -> String {
    at.map(time::moment).unwrap_or_default()
}

fn review(batch: &Recent) -> Vec<String> {
    vec![
        batch.title.clone(),
        time::moment(batch.created_at),
        batch.companies.to_string(),
        batch.done.to_string(),
        batch.failed.to_string(),
        batch.state.label().into(),
    ]
}

fn watch(watch: &Watch, people: &Names) -> Vec<String> {
    let content = &watch.content;
    vec![
        content.title.to_string(),
        words::every(content.interval_hours),
        watch.activity.label().into(),
        day(watch.last_success),
        people.of(&content.owner).into(),
    ]
}

fn change(told: &Told, people: &Names) -> Vec<String> {
    let change = &told.change;
    // Somebody can write why it stays open, which is not a review yet.
    let reviewed = change.state == State::Acknowledged;
    let who = change.acknowledged_by.as_deref().filter(|_| reviewed);
    vec![
        told.company.clone(),
        told.news.join(". "),
        time::moment(change.created_at),
        change.state.label().into(),
        people.of(&change.owner).into(),
        change.receipt.clone().unwrap_or_default(),
        who.map(|id| people.of(id).to_owned()).unwrap_or_default(),
        day(change.acknowledged_at.filter(|_| reviewed)),
    ]
}

fn members_of(
    portfolio: &Portfolio,
    cases: &HashMap<String, String>,
    people: &Names,
) -> Vec<Vec<String>> {
    let member = |member: &portfolio::Member| {
        let groups: Vec<&str> = member.tags.iter().map(|tag| tag.as_str()).collect();
        Some(vec![
            portfolio.content.title.to_string(),
            cases.get(member.case_id.as_str())?.clone(),
            member.relationship.to_string(),
            people.of(&member.owner).into(),
            member.next_review.map(|at| time::date(at.local_date())).unwrap_or_default(),
            groups.join(", "),
        ])
    };
    portfolio.content.members.iter().filter_map(member).collect()
}

fn thing(thing: &Thing, people: &Names) -> Vec<String> {
    let who: Vec<&str> = thing.people.iter().map(|id| people.of(id)).collect();
    vec![
        thing.title.clone(),
        thing.kind.label().into(),
        thing.detail.clone().unwrap_or_default(),
        who.join(", "),
        day(thing.looked_at),
    ]
}

fn new(news: &News) -> Vec<String> {
    let found = &news.finding;
    let text = |value: &Option<String>| value.clone().unwrap_or_default();
    vec![
        news.thing.clone(),
        time::moment(news.found_at),
        found.what.clone(),
        text(&found.title),
        text(&found.detail),
        text(&found.before),
        text(&found.now),
        portal::name(&found.dataset).into(),
    ]
}
