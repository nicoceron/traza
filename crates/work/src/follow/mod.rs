//! What the people of a workspace follow: public bodies, contracts, companies, searches and the
//! money of a place. Traza looks at each one once a day and keeps what was not there before.

pub mod compare;
mod example;
pub mod letters;
pub mod look;
pub mod news;

use traza_access::plan::{self, Allowance, Measure};
use traza_db::{Event, Lease, Tx, json_column};
use traza_kit::{At, Error, Result, choice, rusqlite};
use traza_market::{
    followed::{self, Subject},
    portal,
};
use traza_net::Lake;
use traza_web::App;

pub use example::example;

use crate::store;

/// Whoever may read about public bodies and companies may follow them.
pub const READ: &str = "entity:read";

/// Pages of what is followed and of what is new in it.
pub const HERE: &str = "/work/siguiendo";
pub const NEWS: &str = "/work/novedades";

pub fn href(id: &str) -> String {
    format!("{HERE}/{id}")
}

choice! {
    pub enum Kind {
        Body = "body" => "Entidad pública",
        Contract = "contract" => "Contrato",
        Company = "company" => "Empresa",
        Search = "search" => "Búsqueda",
        Place = "place" => "Gasto público",
    }
}

impl Kind {
    /// What somebody asks to follow, as anybody else who asks for it would.
    pub fn subject(self, key: &str) -> Result<Subject> {
        match self {
            Self::Body => followed::buyer(key),
            Self::Contract => followed::deal(key),
            Self::Company => followed::firm(key),
            Self::Search => followed::question(key),
            Self::Place => traza_spending::followed::subject(key),
        }
    }
}

/// Something that somebody follows.
#[derive(Debug, Clone)]
pub struct Thing {
    pub thing_id: String,
    pub kind: Kind,
    pub key: String,
    pub title: String,
    pub detail: Option<String>,
    pub href: String,
    pub next_at: At,
    pub looked_at: Option<At>,
    /// Why the last look could not read everything.
    pub trouble: Option<String>,
    failures: i64,
    lease: Option<Lease>,
    /// Who follows it and can enter today, the first one first.
    pub people: Vec<String>,
    /// The plan of the workspace has no room for it, so nobody looks at it.
    pub paused: bool,
}

impl Thing {
    /// Whether somebody is looking at it now, or is about to for the first time.
    pub fn busy(&self, now: At) -> bool {
        let first = self.looked_at.is_none() && self.trouble.is_none() && self.next_at <= now;
        !self.paused && (first || self.held(now))
    }

    fn held(&self, now: At) -> bool {
        self.lease.as_ref().is_some_and(|lease| lease.live(now))
    }

    pub fn has(&self, person: &str) -> bool {
        self.people.iter().any(|one| one == person)
    }
}

/// Whether what is followed today is in the made-up data. What was followed with the other one
/// waits until it comes back.
pub fn made(app: &App) -> bool {
    portal::demonstration(app.get::<Lake>())
}

const COLUMNS: &str =
    "t.thing_id, t.kind, t.key, t.title, t.detail, t.href, t.next_at, t.looked_at,
    t.trouble, t.failures, t.lease_token, t.lease_until,
    (SELECT json_group_array(principal_id) FROM (
        SELECT f.principal_id FROM follow_person f
        JOIN identity_principal p ON p.principal_id = f.principal_id AND p.active = 1
        WHERE f.thing_id = t.thing_id ORDER BY f.since, f.principal_id))";

fn read(row: &rusqlite::Row<'_>) -> rusqlite::Result<Thing> {
    let held = (row.get::<_, Option<String>>(10)?, row.get::<_, Option<At>>(11)?);
    Ok(Thing {
        thing_id: row.get(0)?,
        kind: row.get(1)?,
        key: row.get(2)?,
        title: row.get(3)?,
        detail: row.get(4)?,
        href: row.get(5)?,
        next_at: row.get(6)?,
        looked_at: row.get(7)?,
        trouble: row.get(8)?,
        failures: row.get(9)?,
        lease: held.0.zip(held.1).map(|(token, until)| Lease { token, until }),
        people: json_column(row, 12)?,
        paused: false,
    })
}

/// Everything that the workspace follows, the oldest first.
pub fn things(tx: &Tx, made: bool) -> Result<Vec<Thing>> {
    let sql = format!(
        "SELECT {COLUMNS} FROM follow_thing t WHERE t.tenant_id = ? AND t.made = ?
         ORDER BY t.created_at, t.thing_id"
    );
    let mut things = tx.all(&sql, (tx.tenant()?, made), read)?;
    let paused = beyond(tx, &things)?;
    for (thing, paused) in things.iter_mut().zip(paused) {
        thing.paused = paused;
    }
    Ok(things)
}

/// Which of these do not fit in the plan of the workspace. The oldest ones do.
fn beyond(tx: &Tx, things: &[Thing]) -> Result<Vec<bool>> {
    let allowance = plan::allowance(tx)?;
    let Some(most) = allowance.most(Measure::Watched) else { return Ok(vec![false; things.len()]) };
    let watches = "SELECT COUNT(*) FROM repeat_watch WHERE tenant_id = ? AND enabled = 1";
    // Without a plan the lists of nobody are read, and one public body is still looked at.
    let (free, mut left) = match allowance {
        Allowance::Reading => (true, most),
        _ => (false, most - tx.count(watches, [tx.tenant()?])?),
    };
    let mut fits = |thing: &Thing| {
        let fits = left > 0 && (!free || thing.kind == Kind::Body);
        left -= i64::from(fits);
        fits
    };
    Ok(things.iter().map(|thing| !fits(thing)).collect())
}

fn find(tx: &Tx, made: bool, id: &str) -> Result<Option<Thing>> {
    Ok(things(tx, made)?.into_iter().find(|thing| thing.thing_id == id))
}

/// One of them, for whoever may read it.
pub fn thing(tx: &Tx, made: bool, id: &str) -> Result<Thing> {
    store::scope(tx, READ)?;
    find(tx, made, id)?.ok_or_else(|| {
        Error::missing("FOLLOW_NOT_FOUND", "Eso ya no lo sigue nadie o no tienes acceso.")
    })
}

fn known(tx: &Tx, made: bool, kind: Kind, key: &str) -> Result<Option<String>> {
    tx.value(
        "SELECT thing_id FROM follow_thing
         WHERE tenant_id = ? AND kind = ? AND key = ? AND made = ?",
        (tx.tenant()?, kind, key, made),
    )
}

/// The one that is about something, when the person of this transaction follows it.
pub fn mine(tx: &Tx, made: bool, kind: Kind, key: &str) -> Result<Option<String>> {
    let Some(id) = known(tx, made, kind, key)? else { return Ok(None) };
    let own = "SELECT 1 FROM follow_person WHERE thing_id = ? AND principal_id = ?";
    Ok(tx.exists(own, (&id, tx.principal_id()?))?.then_some(id))
}

/// Follows something, or joins whoever already does. `title` is how the page calls it until a
/// look says it better. Answers with its identifier and whether nobody followed it before.
pub fn follow(
    tx: &Tx,
    made: bool,
    kind: Kind,
    subject: &Subject,
    title: &str,
) -> Result<(String, bool)> {
    let tenant = store::scope(tx, READ)?;
    let known = known(tx, made, kind, &subject.key)?;
    let new = known.is_none();
    let id = match known {
        Some(id) => id,
        None => {
            room(tx, made, kind)?;
            let id = tx.id("follow");
            let title = subject.title.as_deref().unwrap_or(title);
            let title = if title.trim().is_empty() { kind.label() } else { title };
            tx.run(
                "INSERT INTO follow_thing (thing_id, tenant_id, kind, key, title, href, made,
                    created_by, created_at, next_at)
                 VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?9)",
                (
                    &id,
                    tenant,
                    kind,
                    &subject.key,
                    title,
                    &subject.href,
                    made,
                    tx.principal_id()?,
                    tx.now(),
                ),
            )?;
            id
        }
    };
    join(tx, &id)?;
    Ok((id, new))
}

/// Adds the person of this transaction to whoever follows something.
pub fn join(tx: &Tx, id: &str) -> Result<()> {
    let person = tx.principal_id()?;
    let added = tx.run(
        "INSERT INTO follow_person VALUES (?, ?, ?) ON CONFLICT(thing_id, principal_id) DO NOTHING",
        (id, person, tx.now()),
    )?;
    letters::begin(tx, person)?;
    if added > 0 {
        tx.audit(event("thing_followed", id))?;
    }
    Ok(())
}

/// Stops following something. What nobody follows goes away with its news.
pub fn leave(tx: &Tx, id: &str) -> Result<()> {
    store::scope(tx, READ)?;
    let left = tx.run(
        "DELETE FROM follow_person WHERE thing_id = ? AND principal_id = ?",
        (id, tx.principal_id()?),
    )?;
    if left > 0 {
        tx.audit(event("thing_left", id))?;
    }
    tx.run(
        "DELETE FROM follow_thing WHERE thing_id = ?1 AND tenant_id = ?2
           AND NOT EXISTS (SELECT 1 FROM follow_person f WHERE f.thing_id = ?1)",
        (id, tx.tenant()?),
    )?;
    Ok(())
}

fn event(name: &str, id: &str) -> Event {
    Event::new(name, READ, "followed_thing", id).reason("public_data_followed")
}

/// Fails when the plan has no room for one more.
fn room(tx: &Tx, made: bool, kind: Kind) -> Result<()> {
    if !matches!(plan::allowance(tx)?, Allowance::Reading) {
        return plan::admit(tx, Measure::Watched, 1);
    }
    let body = things(tx, made)?.into_iter().find(|thing| thing.kind == Kind::Body);
    let message = match (kind, body) {
        (Kind::Body, None) => return Ok(()),
        (Kind::Body, Some(body)) => format!(
            "Sin un plan puedes seguir una entidad pública, y ya sigues {}. Déjala o elige un plan.",
            body.title
        ),
        _ => "Sin un plan puedes seguir una entidad pública. Para lo demás elige un plan.".into(),
    };
    let refused = Error::forbidden("PLAN_LIMIT_REACHED", message);
    Err(refused.with("measure", Measure::Watched.as_str()).with("limit", 1))
}

/// Forgets who cannot enter any more, and what they alone followed.
pub fn sweep(tx: &Tx) -> Result<()> {
    tx.run(
        "DELETE FROM follow_person WHERE principal_id IN
            (SELECT principal_id FROM identity_principal WHERE active = 0)",
        [],
    )?;
    tx.run(
        "DELETE FROM follow_thing WHERE NOT EXISTS
            (SELECT 1 FROM follow_person f WHERE f.thing_id = follow_thing.thing_id)",
        [],
    )?;
    Ok(())
}
