//! Letters that wait for the mail service. Each one is written in the transaction of what it is
//! about, goes once, and is tried again when the service does not take it.

use chrono::TimeDelta;
use futures::{StreamExt, stream};
use traza_db::{Actor, Lease, Row, Tx, rusqlite};
use traza_kit::{At, Error, Result, canonical, choice};
use traza_web::Shared;

use crate::{Mailer, Trouble, letter::Letter, post::Refusal};

/// Minutes to wait after each attempt. The last wait repeats while the letter is still useful.
const WAITS: [i64; 5] = [1, 5, 20, 60, 180];
/// Letters that travel at the same time, and those of one round.
const TOGETHER: usize = 4;
const ROUND: i64 = 40;
const ROUNDS: usize = 25;
/// Days that what came of a letter is kept, for whoever says that it never arrived.
const KEPT: i64 = 90;

choice! {
    pub enum Kind {
        Entry = "entry" => "Enlace para entrar",
        Invite = "invite" => "Invitación",
        Account = "account" => "Aviso sobre la cuenta",
        News = "news" => "Novedades",
        Address = "address" => "Confirmación de un correo",
        /// To somebody whose workspace was erased. It is forgotten as soon as it goes.
        Goodbye = "goodbye" => "Comprobante de borrado",
    }
}

choice! {
    pub enum State {
        Waiting = "waiting" => "Por enviar",
        Sent = "sent" => "Enviado",
        Failed = "failed" => "No salió",
    }
}

/// Where a letter goes, what it is about and until when it is worth sending.
pub struct Order<'a> {
    pub kind: Kind,
    pub to: &'a str,
    /// Two letters about the same thing are one.
    pub about: String,
    pub until: At,
    /// The workspace that it is about, when it is one.
    pub tenant: Option<&'a str>,
}

impl Mailer {
    /// Puts a letter in the queue. Answers whether it was a new one.
    pub fn queue(&self, tx: &Tx, order: &Order, letter: &Letter) -> Result<bool> {
        let sealed = self.safe.vault()?.seal(&canonical(letter))?;
        let added = tx.run(
            "INSERT INTO mail_letter (letter_id, tenant_id, kind, recipient, about, sealed, state,
                next_attempt_at, expires_at, created_at)
             VALUES (?1, ?2, ?3, ?4, ?5, ?6, 'waiting', ?7, ?8, ?7)
             ON CONFLICT(about) DO NOTHING",
            (
                tx.id("letter"),
                order.tenant,
                order.kind,
                order.to,
                &order.about,
                sealed,
                tx.now(),
                order.until,
            ),
        )?;
        Ok(added > 0)
    }
}

/// One attempt that began.
struct Turn {
    id: String,
    to: String,
    sealed: String,
    attempt: i64,
    lease: Lease,
}

/// Sends everything that is due. The letters that stop being useful sooner go first.
pub(crate) async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("letters");
    for _ in 0..ROUNDS {
        let due: Vec<String> = app.db.read(&system, |tx| {
            tx.values(
                "SELECT letter_id FROM mail_letter WHERE state = 'waiting' AND next_attempt_at <= ?
                 ORDER BY expires_at, created_at LIMIT ?",
                (tx.now(), ROUND),
            )
        })?;
        let last = due.len() < ROUND as usize;
        let app = &app;
        stream::iter(due)
            .for_each_concurrent(TOGETHER, |id| async move {
                if let Err(error) = one(app, &id).await {
                    tracing::error!(letter = id, %error, "letter not processed");
                }
            })
            .await;
        if last {
            break;
        }
    }
    Ok(())
}

async fn one(app: &Shared, id: &str) -> Result<()> {
    let system = Actor::system("letters");
    let mailer = app.get::<Mailer>();
    let Some(turn) = app.db.write(&system, |tx| claim(tx, id))? else { return Ok(()) };
    let refusal = match open(mailer, &turn.sealed) {
        Ok(letter) => mailer.post.send(&turn.id, &turn.to, &letter).await.err(),
        Err(error) => {
            tracing::error!(letter = id, %error, "letter unreadable");
            Some(Refusal { trouble: Trouble::Refused, again: false })
        }
    };
    app.db.write(&system, |tx| complete(tx, &turn, refusal))
}

fn open(mailer: &Mailer, sealed: &str) -> Result<Letter> {
    let text = mailer.safe.vault()?.unseal(sealed)?;
    serde_json::from_str(&text).map_err(Error::internal)
}

/// Takes a letter that is due, unless it is no longer worth sending.
fn claim(tx: &Tx, id: &str) -> Result<Option<Turn>> {
    let found = tx.one(
        "SELECT recipient, sealed, attempts, expires_at, lease_until, lease_token FROM mail_letter
         WHERE letter_id = ? AND state = 'waiting' AND next_attempt_at <= ?",
        (id, tx.now()),
        |row| {
            let held = (row.get::<_, Option<String>>(5)?, row.get::<_, Option<At>>(4)?);
            let turn = Turn {
                id: id.to_owned(),
                to: row.get(0)?,
                sealed: row.get::<_, Option<String>>(1)?.unwrap_or_default(),
                attempt: row.get::<_, i64>(2)? + 1,
                lease: Lease::new(tx, TimeDelta::minutes(2)),
            };
            Ok((turn, row.get::<_, At>(3)?, held))
        },
    )?;
    let Some((turn, expires, held)) = found else { return Ok(None) };
    if let (Some(token), Some(until)) = held
        && (Lease { token, until }).live(tx.now())
    {
        return Ok(None);
    }
    if expires <= tx.now() {
        finish(tx, id, State::Failed, Some(Trouble::Late))?;
        return Ok(None);
    }
    tx.run(
        "UPDATE mail_letter SET attempts = ?, lease_token = ?, lease_until = ?
         WHERE letter_id = ?",
        (turn.attempt, &turn.lease.token, turn.lease.until, id),
    )?;
    Ok(Some(turn))
}

fn complete(tx: &Tx, turn: &Turn, refusal: Option<Refusal>) -> Result<()> {
    let sql = "SELECT 1 FROM mail_letter WHERE letter_id = ? AND lease_token = ?";
    if !tx.exists(sql, (&turn.id, &turn.lease.token))? {
        return Ok(());
    }
    match refusal {
        None => finish(tx, &turn.id, State::Sent, None),
        Some(refusal) if !refusal.again => {
            finish(tx, &turn.id, State::Failed, Some(refusal.trouble))
        }
        Some(refusal) => {
            let tried = usize::try_from(turn.attempt - 1).unwrap_or_default();
            let wait = TimeDelta::minutes(WAITS[tried.min(WAITS.len() - 1)]);
            tx.run(
                "UPDATE mail_letter SET next_attempt_at = ?, trouble = ?, lease_token = NULL,
                    lease_until = NULL WHERE letter_id = ?",
                (tx.now() + wait, refusal.trouble, &turn.id),
            )?;
            Ok(())
        }
    }
}

fn finish(tx: &Tx, id: &str, state: State, trouble: Option<Trouble>) -> Result<()> {
    let gone = "DELETE FROM mail_letter WHERE letter_id = ? AND kind = ?";
    if tx.run(gone, (id, Kind::Goodbye))? > 0 {
        return Ok(());
    }
    tx.run(
        "UPDATE mail_letter SET state = ?, trouble = ?, sealed = NULL, lease_token = NULL,
            lease_until = NULL, finished_at = ? WHERE letter_id = ?",
        (state, trouble, tx.now(), id),
    )?;
    Ok(())
}

pub(crate) async fn sweep(app: Shared) -> Result<()> {
    app.db.write(&Actor::system("letters"), |tx| {
        let old = tx.now() - TimeDelta::days(KEPT);
        tx.run("DELETE FROM mail_letter WHERE finished_at <= ?", [old])?;
        Ok(())
    })
}

/// What came of a letter.
#[derive(Debug, Clone)]
pub struct Last {
    pub kind: Kind,
    pub state: State,
    pub trouble: Option<Trouble>,
    /// When it went, or when it was written if it has not.
    pub at: At,
}

impl Last {
    fn read(row: &Row<'_>) -> rusqlite::Result<Self> {
        let finished: Option<At> = row.get(3)?;
        Ok(Self {
            kind: row.get(0)?,
            state: row.get(1)?,
            trouble: row.get(2)?,
            at: finished.map_or_else(|| row.get(4), Ok)?,
        })
    }
}

const LAST: &str = "SELECT kind, state, trouble, finished_at, created_at FROM mail_letter";

/// The last letter that a workspace wrote to somebody.
pub fn last(tx: &Tx, to: &str) -> Result<Option<Last>> {
    let sql = format!(
        "{LAST} WHERE recipient = ? AND tenant_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1"
    );
    tx.one(&sql, (to, tx.tenant()?), Last::read)
}

/// Letters of one kind that a workspace has written since an instant.
pub fn written(tx: &Tx, tenant: &str, kind: Kind, since: At) -> Result<i64> {
    let sql =
        "SELECT COUNT(*) FROM mail_letter WHERE tenant_id = ? AND kind = ? AND created_at >= ?";
    tx.count(sql, (tenant, kind, since))
}

/// What came of the letter about one thing.
pub fn about(tx: &Tx, about: &str) -> Result<Option<Last>> {
    tx.one(&format!("{LAST} WHERE about = ?"), [about], Last::read)
}

/// The last letter that went and the last one that did not, for whoever administers the
/// installation.
pub fn standing(tx: &Tx) -> Result<(Option<Last>, Option<Last>)> {
    let sent = format!("{LAST} WHERE state = 'sent' ORDER BY finished_at DESC LIMIT 1");
    let stuck = format!(
        "{LAST} WHERE trouble IS NOT NULL AND trouble <> 'late'
         ORDER BY COALESCE(finished_at, next_attempt_at) DESC LIMIT 1"
    );
    Ok((tx.one(&sent, [], Last::read)?, tx.one(&stuck, [], Last::read)?))
}
