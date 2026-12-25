//! Looks at everything that is followed, once a day and before people begin to work.

use std::time::Duration;

use chrono::TimeDelta;
use futures::{StreamExt, stream};
use traza_db::{Actor, Lease, Tx};
use traza_kit::{At, Error, Result, canonical};
use traza_market::{
    followed::{self, Look},
    parts::explained,
    portal,
};
use traza_net::lake::anew;
use traza_web::{App, Caller, Shared};

use super::{
    Kind, Thing, compare,
    compare::Seen,
    find, made,
    news::{self, Finding},
    sweep, thing,
};

/// How long one look may take, and how long nobody else takes its turn.
const LONGEST: Duration = Duration::from_secs(8 * 60);
const PATIENCE: TimeDelta = TimeDelta::minutes(10);
/// Looks at the same time, and those that one round takes.
const TOGETHER: usize = 3;
const ROUND: i64 = 500;
/// Minutes after midnight from which the day is looked at, and those that it is spread over, so
/// that no source gets every question at once.
const DAWN: i64 = 4 * 60;
const SPREAD: u64 = 120;
/// How old an answer can be the first time.
const RECENT: TimeDelta = TimeDelta::hours(6);
/// Between two looks that somebody asks for.
pub const APART: TimeDelta = TimeDelta::minutes(10);

/// Looks at everything whose hour came.
pub async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("looks");
    let made = made(&app);
    let gone = "SELECT 1 FROM follow_person f JOIN identity_principal p
                ON p.principal_id = f.principal_id AND p.active = 0";
    if app.db.read(&system, |tx| tx.exists(gone, []))? {
        app.db.write(&system, sweep)?;
    }
    let due: Vec<(String, String)> = app.db.read(&system, |tx| {
        tx.all(
            "SELECT t.tenant_id, t.thing_id FROM follow_thing t
             JOIN identity_tenant i ON i.tenant_id = t.tenant_id AND i.status = 'active'
             WHERE t.made = ? AND t.next_at <= ? ORDER BY t.next_at, t.thing_id LIMIT ?",
            (made, tx.now(), ROUND),
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
    })?;
    let app = &app;
    stream::iter(due)
        .for_each_concurrent(TOGETHER, |(tenant, id)| async move {
            report(one(app, &tenant, &id).await, &id);
        })
        .await;
    Ok(())
}

/// Looks right away at something that somebody just followed.
pub fn soon(caller: &Caller, id: &str) {
    let Some(tenant) = caller.viewer.tenant.clone().filter(|_| caller.cfg.jobs) else { return };
    let (app, id) = (caller.app.clone(), id.to_owned());
    tokio::spawn(async move { report(one(&app, &tenant, &id).await, &id) });
}

fn report(done: Result<()>, id: &str) {
    if let Err(error) = done {
        tracing::error!(thing = id, %error, "followed thing not looked at");
    }
}

/// Whether somebody may ask for another look of this now.
pub fn can(thing: &Thing, now: At) -> bool {
    !thing.paused && !thing.busy(now) && thing.looked_at.is_none_or(|at| at + APART <= now)
}

/// Whether some source has more about this than what a look compares.
pub fn cut(tx: &Tx, id: &str) -> Result<bool> {
    Ok(seen(tx, id)?.is_some_and(|seen| seen.cut()))
}

fn seen(tx: &Tx, id: &str) -> Result<Option<Seen>> {
    let kept: Option<Option<String>> =
        tx.value("SELECT seen_json FROM follow_thing WHERE thing_id = ?", [id])?;
    Ok(kept.flatten().map(|text| serde_json::from_str(&text)).transpose()?)
}

/// Makes the next look of something be now. Answers whether it does.
pub fn ask(tx: &Tx, made: bool, id: &str) -> Result<bool> {
    let can = can(&thing(tx, made, id)?, tx.now());
    if can {
        tx.run("UPDATE follow_thing SET next_at = ? WHERE thing_id = ?", (tx.now(), id))?;
    }
    Ok(can)
}

/// One look that began.
struct Turn {
    thing: Thing,
    seen: Option<Seen>,
    lease: Lease,
    began: At,
}

async fn one(app: &Shared, tenant: &str, id: &str) -> Result<()> {
    let system = Actor::system("looks").within(tenant);
    let made = made(app);
    let Some(turn) = app.db.write(&system, |tx| begin(tx, made, id))? else { return Ok(()) };
    let since = turn.thing.looked_at.unwrap_or(turn.began - RECENT);
    let look = read(app, turn.thing.kind, &turn.thing.key, since, turn.seen.as_ref());
    let found = tokio::time::timeout(LONGEST, look).await.unwrap_or_else(|_| {
        Err(Error::unavailable("SOURCE_UNAVAILABLE", "La fuente tardó demasiado en responder."))
    });
    app.db.write(&system, |tx| end(tx, turn, found))
}

fn begin(tx: &Tx, made: bool, id: &str) -> Result<Option<Turn>> {
    // Whoever followed it may have left in the meantime.
    let Some(thing) = find(tx, made, id)? else { return Ok(None) };
    let now = tx.now();
    if thing.next_at > now || thing.held(now) {
        return Ok(None);
    }
    if thing.paused || thing.people.is_empty() {
        let sql = "UPDATE follow_thing SET next_at = ? WHERE thing_id = ?";
        tx.run(sql, (tomorrow(id, now), id))?;
        return Ok(None);
    }
    let lease = Lease::new(tx, PATIENCE);
    let sql = "UPDATE follow_thing SET lease_token = ?, lease_until = ? WHERE thing_id = ?";
    tx.run(sql, (&lease.token, lease.until, id))?;
    Ok(Some(Turn { thing, seen: seen(tx, id)?, lease, began: now }))
}

/// What the sources say of something, asked again when their answer is from before `since`.
pub(super) async fn read(
    app: &App,
    kind: Kind,
    key: &str,
    since: At,
    seen: Option<&Seen>,
) -> Result<Look> {
    // The first look tells nothing about projects, so it does not need their names.
    let known = |number: &str| seen.is_none_or(|seen| seen.knows("proyectos", number));
    anew(since, async {
        match kind {
            Kind::Body => followed::body(app, key).await,
            Kind::Contract => followed::contract(app, key).await,
            Kind::Company => followed::company(app, key).await,
            Kind::Search => followed::search(app, key).await,
            Kind::Place => traza_spending::followed::place(app, key, known).await,
        }
    })
    .await
}

fn end(tx: &Tx, turn: Turn, found: Result<Look>) -> Result<()> {
    let id = &turn.thing.thing_id;
    let held: Option<Option<String>> =
        tx.value("SELECT lease_token FROM follow_thing WHERE thing_id = ?", [id])?;
    if held.flatten().as_ref() != Some(&turn.lease.token) {
        return Ok(());
    }
    let error = match found {
        Ok(look) => return done(tx, &turn.thing, turn.seen, look),
        Err(error) => error,
    };
    let (next, failures) = later(&turn.thing, &error, tx.now());
    tracing::warn!(thing = id, code = error.code(), "followed thing not read");
    tx.run(
        "UPDATE follow_thing SET next_at = ?, failures = ?, trouble = ?,
            lease_token = NULL, lease_until = NULL WHERE thing_id = ?",
        (next, failures, explained(error).message(), id),
    )?;
    Ok(())
}

/// Keeps what a look found that was not `seen` before, and when the next one is.
pub(super) fn done(tx: &Tx, thing: &Thing, seen: Option<Seen>, look: Look) -> Result<()> {
    let (id, now) = (&thing.thing_id, tx.now());
    let (title, detail) = (look.title.clone(), look.detail.clone());
    let (seen, news) = compare::compare(seen, look, now.local_date());
    keep(tx, thing, &news)?;
    tx.run(
        "UPDATE follow_thing SET title = COALESCE(?, title), detail = COALESCE(?, detail),
            seen_json = ?, looked_at = ?, next_at = ?, failures = 0, trouble = NULL,
            lease_token = NULL, lease_until = NULL WHERE thing_id = ?",
        (title, detail, canonical(&seen), now, tomorrow(id, now), id),
    )?;
    Ok(())
}

fn keep(tx: &Tx, thing: &Thing, news: &[Finding]) -> Result<()> {
    /// Days that news are kept.
    const KEPT: TimeDelta = TimeDelta::days(400);
    news::keep(tx, &thing.thing_id, news)?;
    let old = "DELETE FROM follow_news WHERE thing_id = ? AND found_at < ?";
    tx.run(old, (&thing.thing_id, tx.now() - KEPT))?;
    Ok(())
}

/// When to try again after a source that did not answer: twice more in the morning, and then
/// with the looks of the next day.
fn later(thing: &Thing, error: &Error, now: At) -> (At, i64) {
    // Somebody closed the source here, so it is not to blame.
    if portal::switched_off(error) || portal::paused(error).is_some() {
        return (now + TimeDelta::hours(1), thing.failures);
    }
    let failures = thing.failures + 1;
    let next = match failures % 3 {
        1 => now + TimeDelta::minutes(30),
        2 => now + TimeDelta::hours(2),
        _ => tomorrow(&thing.thing_id, now),
    };
    (next, failures)
}

/// The moment of the next day at which something is looked at, always the same one.
fn tomorrow(id: &str, now: At) -> At {
    let place = id.bytes().fold(7_u64, |sum, byte| sum.wrapping_mul(31).wrapping_add(byte.into()));
    let minutes = DAWN + (place % SPREAD) as i64;
    At::end_of(now.local_date()) + TimeDelta::minutes(minutes)
}
