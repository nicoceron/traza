//! One letter for each person on the days when something they follow changed, and once a week what
//! was looked at although nothing did.

use chrono::{Datelike, TimeDelta};
use traza_access::letters::{Reader, What, readers};
use traza_cases::Cases;
use traza_db::{Actor, Tx};
use traza_kit::{At, Result, fmt, text::excerpt, time};
use traza_mail::{Change, Kind, Letter, Order, State, about, mailer};
use traza_market::portal;
use traza_web::{App, Shared};

use super::{
    Thing, made,
    news::{Filter, News},
    things,
};
use crate::{
    change,
    ui::{Told, told},
};

/// Things that a letter tells, and news of each one. The rest is a tap away.
const THINGS: usize = 10;
const EACH: usize = 5;
/// What the weekly line names.
const NAMED: usize = 20;
/// News of one letter that are read.
const MOST: usize = 500;
/// What was found before is not told any more, however long somebody went without letters.
const OLD: TimeDelta = TimeDelta::days(7);
/// How long a look can be missing before the weekly line says so.
const LATE: TimeDelta = TimeDelta::days(2);

/// Writes down from when a person is told what is new.
pub fn begin(tx: &Tx, person: &str) -> Result<()> {
    tx.run(
        "INSERT INTO follow_reader
            (tenant_id, principal_id, changes_told, changes_from, weekly_at)
         SELECT ?1, ?2, last, last, ?3
         FROM (SELECT COALESCE(MAX(event_id), 0) AS last FROM repeat_change_revision) WHERE TRUE
         ON CONFLICT(tenant_id, principal_id) DO NOTHING",
        (tx.tenant()?, person, tx.now()),
    )?;
    Ok(())
}

/// Somebody whose hour came and who got nothing today.
struct Turn {
    person: String,
    news: bool,
    weekly: bool,
    /// Until where they were told, unless they have only watched companies so far.
    mark: Option<Mark>,
}

struct Mark {
    /// The last news and the last change that a letter told, and those before it.
    told: (i64, i64),
    before: (i64, i64),
    told_on: Option<String>,
    /// When the last weekly line was written, or when they began to follow something.
    weekly_at: At,
}

/// What there is to say to somebody.
struct Digest {
    news: Vec<News>,
    changes: Vec<Told>,
    week: Option<Week>,
    /// Where this letter begins.
    from: (i64, i64),
}

/// How each thing did since the last weekly line.
struct Week {
    rows: Vec<(String, String)>,
    /// Those that do not fit.
    more: usize,
    news: i64,
    things: usize,
}

/// Writes the letters whose hour came.
pub async fn run(app: Shared) -> Result<()> {
    if mailer(&app).is_none() {
        return Ok(());
    }
    let made = made(&app);
    let sql = "SELECT t.tenant_id FROM identity_tenant t WHERE t.status = 'active' AND (
                   EXISTS (SELECT 1 FROM follow_thing f WHERE f.tenant_id = t.tenant_id)
                OR EXISTS (SELECT 1 FROM repeat_watch w WHERE w.tenant_id = t.tenant_id))";
    let tenants: Vec<String> =
        app.db.read(&Actor::system("news-letters"), |tx| tx.values(sql, []))?;
    for tenant in tenants {
        let system = Actor::system("news-letters").within(&tenant);
        // Looking does not stop anybody, so a transaction that writes waits for something to say.
        let due = app.db.read(&system, |tx| {
            for turn in turns(tx, made)? {
                if turn.mark.is_none() || digest(tx, &app, made, &turn)?.is_some() {
                    return Ok(true);
                }
            }
            Ok(false)
        });
        let done = due.and_then(|due| {
            if due { app.db.write(&system, |tx| send(tx, &app, made)) } else { Ok(()) }
        });
        if let Err(error) = done {
            tracing::error!(tenant, %error, "news not written");
        }
    }
    Ok(())
}

fn turns(tx: &Tx, made: bool) -> Result<Vec<Turn>> {
    let now = tx.now().local();
    tx.all(
        "SELECT p.principal_id, COALESCE(m.news, 1), COALESCE(m.weekly, 1), r.told,
            r.changes_told, r.told_from, r.changes_from, r.told_on, r.weekly_at
         FROM identity_principal p
         LEFT JOIN identity_membership i ON i.principal_id = p.principal_id
         LEFT JOIN mail_reader m ON m.tenant_id = p.tenant_id AND m.principal_id = p.principal_id
         LEFT JOIN follow_reader r ON r.tenant_id = p.tenant_id AND r.principal_id = p.principal_id
         WHERE p.tenant_id = ?1 AND p.principal_type = 'user' AND p.active = 1
           AND COALESCE(i.email, m.address) IS NOT NULL
           AND (COALESCE(m.news, 1) = 1 OR COALESCE(m.weekly, 1) = 1)
           AND COALESCE(m.hour, 7) <= ?2 AND (r.told_on IS NULL OR r.told_on < ?3)
           AND (EXISTS (SELECT 1 FROM follow_person f
                        JOIN follow_thing t ON t.thing_id = f.thing_id AND t.made = ?4
                        WHERE f.principal_id = p.principal_id)
             OR EXISTS (SELECT 1 FROM repeat_watch w WHERE w.tenant_id = ?1
                        AND w.payload_json ->> '$.owner' = p.principal_id))",
        (tx.tenant()?, chrono::Timelike::hour(&now), now.date_naive().to_string(), made),
        |row| {
            let told: Option<i64> = row.get(3)?;
            Ok(Turn {
                person: row.get(0)?,
                news: row.get(1)?,
                weekly: row.get(2)?,
                mark: match told {
                    None => None,
                    Some(told) => Some(Mark {
                        told: (told, row.get(4)?),
                        before: (row.get(5)?, row.get(6)?),
                        told_on: row.get(7)?,
                        weekly_at: row.get(8)?,
                    }),
                },
            })
        },
    )
}

/// What makes the letter of a day the only one.
fn name(tx: &Tx, person: &str, day: &str) -> Result<String> {
    Ok(format!("news:{}:{person}:{day}", tx.tenant()?))
}

fn digest(tx: &Tx, app: &App, made: bool, turn: &Turn) -> Result<Option<Digest>> {
    let Some(mark) = &turn.mark else { return Ok(None) };
    let now = tx.now();
    let mut own = things(tx, made)?;
    own.retain(|thing| thing.has(&turn.person) && !thing.paused);
    // The letter waits for the looks of the day, so that it tells everything at once.
    if own.iter().any(|thing| thing.next_at <= now) {
        return Ok(None);
    }
    let lost = match &mark.told_on {
        Some(day) => about(tx, &name(tx, &turn.person, day)?)?
            .is_some_and(|letter| letter.state == State::Failed),
        None => false,
    };
    let from = if lost { mark.before } else { mark.told };
    // A letter only tells what its reader could open.
    let reader = tx.as_person(&turn.person, tx.tenant()?)?;
    let filter = Filter {
        made,
        person: Some(&turn.person),
        since: Some(now - OLD),
        after: Some(from.0),
        thing: None,
    };
    let news = if turn.news { filter.list(&reader, 0, MOST)? } else { Vec::new() };
    let changes = if turn.news { changed(&reader, app, from.1)? } else { Vec::new() };
    let week = week(&reader, made, turn, mark, &own)?;
    let nothing = news.is_empty() && changes.is_empty() && week.is_none();
    Ok((!nothing).then_some(Digest { news, changes, week, from }))
}

/// What the lists say now of the companies that somebody answers for.
fn changed(tx: &Tx, app: &App, after: i64) -> Result<Vec<Told>> {
    if !tx.can(crate::store::READ) {
        return Ok(Vec::new());
    }
    let ids: Vec<String> = tx.values(
        "SELECT change_id FROM repeat_change_revision
         WHERE tenant_id = ? AND owner = ? AND event IN ('detected', 'recurred')
           AND event_id > ? AND recorded_at >= ?
         GROUP BY change_id ORDER BY MAX(event_id) LIMIT 50",
        (tx.tenant()?, tx.principal_id()?, after, tx.now() - OLD),
    )?;
    let mut open = Vec::new();
    for id in ids {
        match change::get(tx, &id) {
            Ok(change) => open.push(change),
            Err(error) if crate::store::unavailable(&error) => {}
            Err(error) => return Err(error),
        }
    }
    told(tx, app.get::<Cases>(), open)
}

/// The weekly line, on Mondays or on the first day after one on which Traza is open.
fn week(tx: &Tx, made: bool, turn: &Turn, mark: &Mark, own: &[Thing]) -> Result<Option<Week>> {
    let (now, today) = (tx.now(), tx.now().local_date());
    let monday = today - TimeDelta::days(today.weekday().num_days_from_monday().into());
    if !turn.weekly || own.is_empty() || mark.weekly_at.local_date() >= monday {
        return Ok(None);
    }
    let since = Some(mark.weekly_at.max(now - TimeDelta::days(31)));
    let (mut rows, mut all) = (Vec::new(), 0);
    for thing in own {
        let filter = Filter {
            made,
            person: Some(&turn.person),
            thing: Some(&thing.thing_id),
            since,
            after: Some(0),
        };
        let count = filter.count(tx)?;
        all += count;
        let said = match thing.looked_at {
            None => "Todavía no se ha podido mirar".into(),
            Some(at) if at + LATE < now => {
                format!("No se ha podido mirar desde el {}", time::date(at.local_date()))
            }
            Some(_) if count == 0 => "Sin cambios".into(),
            Some(_) => fmt::count(count, "novedad", "novedades"),
        };
        rows.push((excerpt(&thing.title, 90), said));
    }
    let more = rows.len().saturating_sub(NAMED);
    rows.truncate(NAMED);
    Ok(Some(Week { rows, more, news: all, things: own.len() }))
}

fn send(tx: &Tx, app: &App, made: bool) -> Result<()> {
    let Some(mailer) = mailer(app) else { return Ok(()) };
    let readers = readers(tx)?;
    let today = tx.now().local_date().to_string();
    let last = |table: &str, id: &str| {
        tx.count(&format!("SELECT COALESCE(MAX({id}), 0) FROM {table}"), [])
    };
    let upto = (last("follow_news", "news_id")?, last("repeat_change_revision", "event_id")?);
    for turn in turns(tx, made)? {
        if turn.mark.is_none() {
            begin(tx, &turn.person)?;
            continue;
        }
        let Some(reader) = readers.iter().find(|one| one.principal == turn.person) else {
            continue;
        };
        let Some(digest) = digest(tx, app, made, &turn)? else { continue };
        let order = Order {
            kind: Kind::News,
            to: &reader.address,
            about: name(tx, &turn.person, &today)?,
            until: tx.now() + TimeDelta::days(1),
            tenant: Some(tx.tenant()?),
        };
        mailer.queue(tx, &order, &letter(app, made, reader, &digest))?;
        tx.run(
            "UPDATE follow_reader SET told = ?, changes_told = ?, told_from = ?, changes_from = ?,
                told_on = ?, weekly_at = CASE WHEN ? THEN ? ELSE weekly_at END
             WHERE tenant_id = ? AND principal_id = ?",
            (
                upto.0,
                upto.1,
                digest.from.0,
                digest.from.1,
                &today,
                digest.week.is_some(),
                tx.now(),
                tx.tenant()?,
                &turn.person,
            ),
        )?;
    }
    Ok(())
}

/// News of one thing, in the order they were found.
struct Group<'a> {
    title: &'a str,
    href: String,
    news: Vec<&'a News>,
}

fn groups(news: &[News]) -> Vec<Group<'_>> {
    let mut groups: Vec<(&str, Group)> = Vec::new();
    for one in news {
        match groups.iter_mut().find(|(id, _)| *id == one.thing_id) {
            Some((_, group)) => group.news.push(one),
            None => {
                let href = super::href(&one.thing_id);
                groups.push((&one.thing_id, Group { title: &one.thing, href, news: vec![one] }));
            }
        }
    }
    groups.into_iter().map(|(_, group)| group).collect()
}

fn letter(app: &App, made: bool, reader: &Reader, digest: &Digest) -> Letter {
    let groups = groups(&digest.news);
    let mut letter = Letter::new(subject(&groups, digest));
    if made {
        letter = letter.text("Esta instalación tiene datos de ejemplo, así que nada de esto pasó.");
    }
    for group in groups.iter().take(THINGS) {
        letter = letter.heading(group.title, Some(app.cfg.link(&group.href)));
        // Saying that there is one more takes as much room as telling it.
        let fits = if group.news.len() == EACH + 1 { EACH + 1 } else { EACH };
        for one in group.news.iter().take(fits) {
            letter = letter.change(entry(app, one));
        }
        let more = group.news.len().saturating_sub(fits) as i64;
        if more > 0 {
            letter = letter.change(Change {
                what: format!("Y {} novedades más", fmt::int(more)),
                about: Some(("Verlas en Traza".into(), Some(app.cfg.link(&group.href)))),
                ..Change::default()
            });
        }
    }
    let more = groups.len().saturating_sub(THINGS) as i64;
    if more > 0 {
        let more = fmt::count(more, "cosa más que sigues tiene", "cosas más que sigues tienen");
        letter = letter.text(format!("Y {more} novedades."));
    }
    for told in digest.changes.iter().take(THINGS) {
        let href = app.cfg.link(&format!("/changes/{}", told.change.change_id));
        letter = letter
            .heading(told.company.as_str(), Some(href))
            .text(format!("{}.", told.news.join(". ")));
    }
    if let Some(week) = &digest.week {
        // Alone, it is what the subject already says.
        if !groups.is_empty() || !digest.changes.is_empty() {
            letter = letter.heading("Tu semana", None);
        }
        letter = weekly(letter, week);
    }
    letter
        .button("Ver todas las novedades", app.cfg.link(super::NEWS))
        .because("Te escribimos porque sigues esto en Traza.")
        .stop(reader.stop_link(app, What::News))
}

fn entry(app: &App, news: &News) -> Change {
    let one = &news.finding;
    let href = one.href.as_ref().map(|href| match href.strip_prefix('/') {
        Some(_) => app.cfg.link(href),
        None => href.clone(),
    });
    Change {
        what: one.what.clone(),
        about: one.title.clone().map(|title| (title, href)),
        detail: one.detail.clone(),
        before: one.before.clone(),
        now: one.now.clone(),
        source: Some((portal::name(&one.dataset).to_owned(), portal::page(&one.dataset))),
    }
}

fn subject(groups: &[Group], digest: &Digest) -> String {
    let mut titles: Vec<&str> = groups.iter().map(|group| group.title).collect();
    titles.extend(digest.changes.iter().map(|told| told.company.as_str()));
    let short = |title: &str| excerpt(title, 70);
    match (&titles[..], &digest.week) {
        ([], Some(week)) if week.news > 0 => {
            let news = fmt::count(week.news, "novedad", "novedades");
            format!("Esta semana hubo {news} en lo que sigues")
        }
        ([], _) => "Esta semana no cambió nada de lo que sigues".into(),
        ([one], _) => format!("Novedades de {}", short(one)),
        ([one, rest @ ..], _) => format!("Novedades de {} y {} más", short(one), rest.len()),
    }
}

fn weekly(letter: Letter, week: &Week) -> Letter {
    let looked = match week.things {
        1 => "Traza siguió mirando lo que sigues.".to_owned(),
        many => format!("Traza siguió mirando las {many} cosas que sigues."),
    };
    let letter = letter.text(looked).facts(week.rows.clone());
    if week.more == 0 {
        return letter;
    }
    letter.text(format!("Y {} más.", fmt::int(week.more as i64)))
}
