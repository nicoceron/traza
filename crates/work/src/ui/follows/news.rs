//! What is new in what is followed: the page of all of it, and how each thing is told.

use chrono::{NaiveDate, TimeDelta};
use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Result, fmt, time, unchecked};
use traza_market::portal;
use traza_web::{
    Caller, Html, Out, Page, Query, html,
    ui::{self, Item},
};

use super::{
    super::{listing, words},
    Whose, whose,
};
use crate::follow::{
    HERE, NEWS, READ, href, made,
    news::{Filter, Finding, News},
    things,
};

const EACH: usize = 60;
/// How old the news of the first pages can be, and how many they count.
const RECENT: TimeDelta = TimeDelta::days(7);
const MOST: usize = 500;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Asked {
    ver: Option<Whose>,
    pagina: Option<usize>,
}
unchecked!(Asked);

pub(super) async fn page(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require(READ)?;
    let me = caller.viewer.principal.as_str();
    let person = asked.ver.is_none().then_some(me);
    let filter = Filter { made: made(&caller), person, ..Filter::default() };
    Ok(caller.read(|tx| {
        let count = usize::try_from(filter.count(tx)?).unwrap_or_default();
        let pages = count.div_ceil(EACH).max(1);
        let page = asked.pagina.unwrap_or(1).clamp(1, pages);
        let found = filter.list(tx, (page - 1) * EACH, EACH)?;
        let body = html! {
            (whose(asked.ver, &things(tx, filter.made)?, me))
            @if found.is_empty() { (nothing()) }
            @else { (told(&found, tx.now().local_date(), true)) (ui::pager_for(page, pages)) }
        };
        listing(tx, "Novedades", body)
    })?)
}

fn nothing() -> Html {
    ui::empty(
        "Todavía no hay novedades",
        "Traza mira cada mañana lo que sigues. Lo que cambie aparece aquí, con lo que decía antes y lo que dice ahora.",
        ui::btn(HERE, "Ver lo que sigues"),
    )
}

/// `Hoy`, `Ayer`, `22 dic 2026`
fn day(on: NaiveDate, today: NaiveDate) -> String {
    match (today - on).num_days() {
        0 if !time::whole() => "Hoy".into(),
        1 if !time::whole() => "Ayer".into(),
        _ => time::date(on),
    }
}

/// News by day, and inside each one by what they are about when they are `named`.
pub(super) fn told(news: &[News], today: NaiveDate, named: bool) -> Html {
    let same = |a: &News, b: &News| {
        a.found_at.local_date() == b.found_at.local_date()
            && a.finding.first == b.finding.first
            && (!named || a.thing_id == b.thing_id)
    };
    let groups: Vec<&[News]> = news.chunk_by(same).collect();
    html! {
        div.stack.sections {
            @for group in groups {
                @let first = &group[0];
                @let when = if first.finding.first {
                    "En los 7 días antes de seguirlo".to_owned()
                } else {
                    day(first.found_at.local_date(), today)
                };
                section {
                    @if named {
                        div.row.between {
                            h2 { a href=(href(&first.thing_id)) { (first.thing) } }
                            span.muted { (when) }
                        }
                    } @else { h2 { (when) } }
                    (ui::items(group.iter().map(item)))
                }
            }
        }
    }
}

/// One thing that is new, with what it said before and the table that says it.
fn item(news: &News) -> Item {
    let one: &Finding = &news.finding;
    let to = one.href.clone().unwrap_or_else(|| href(&news.thing_id));
    let mut item = Item::new(to, &one.what);
    if one.title.is_some() || one.detail.is_some() {
        item = item.body(html! {
            @if let Some(title) = &one.title { (title) }
            @if one.title.is_some() && one.detail.is_some() { br; }
            @if let Some(detail) = &one.detail { (detail) }
        });
    }
    if let Some(before) = &one.before {
        item = item.meta(html! { "Antes " (before) });
    }
    if let Some(now) = &one.now {
        item = item.meta(html! { "Ahora " strong { (now) } });
    }
    let source = portal::page(&one.dataset);
    item.meta(html! {
        a href=(source) target="_blank" rel="noreferrer" { (portal::name(&one.dataset)) }
    })
}

/// What is new lately in what the person of this transaction follows, one line for each of a few
/// things.
pub(in crate::ui) fn latest(tx: &Tx, made: bool, few: usize) -> Result<Option<Html>> {
    let filter = Filter {
        made,
        person: Some(tx.principal_id()?),
        since: Some(tx.now() - RECENT),
        after: Some(0),
        ..Filter::default()
    };
    let found = filter.list(tx, 0, MOST)?;
    let mut things: Vec<(&News, i64)> = Vec::new();
    for one in &found {
        match things.iter_mut().find(|(first, _)| first.thing_id == one.thing_id) {
            Some((_, more)) => *more += 1,
            None => things.push((one, 0)),
        }
    }
    if things.is_empty() {
        return Ok(None);
    }
    Ok(Some(html! {
        section {
            div.row.between { h2 { "Novedades de lo que sigues" } a href=(NEWS) { "Ver todas" } }
            (ui::items(things.iter().take(few).map(|(first, more)| summary(first, *more))))
        }
    }))
}

fn summary(news: &News, more: i64) -> Item {
    let one = &news.finding;
    let item = Item::new(href(&news.thing_id), news.thing.as_str()).body(html! {
        (one.what)
        @if let (Some(before), Some(now)) = (&one.before, &one.now) { ", de " (before) " a " (now) }
        @if let Some(title) = &one.title { br; (title) }
    });
    let item = if more > 0 {
        item.meta(format!("Y {}", fmt::count(more, "novedad más", "novedades más")))
    } else {
        item
    };
    item.aside(html! { span.muted { (words::moment(news.found_at)) } })
}
