//! The link of a request and the sessions it opens.
//!
//! A link is a secret that opens one request and nothing else. The browser trades it for a
//! session that lasts little, and every transaction checks the session again. A link that is
//! wrong, expired, cancelled or already used always gets the same answer, so nobody learns
//! anything by trying.

use traza_cases::folder;
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{At, Error, Result, sha256};
use traza_web::App;

use crate::{
    chain,
    request::{self, Request, Status, event},
};

/// Minutes a session lasts without being used.
const SESSION_MINUTES: i64 = 60;
const MAX_SESSIONS: i64 = 5;
const MAX_OPENS: i64 = 50;

/// Every reason to refuse a link, as one answer.
pub(crate) fn denied() -> Error {
    Error::unauthorized(
        "KYB_LINK_UNAVAILABLE",
        "Este enlace no abre. Puede estar incompleto, haber vencido, haberse anulado o haberse usado ya para responder.",
    )
}

/// The session of this browser is over. Opening the link again gives another one.
pub(crate) fn ended() -> Error {
    Error::unauthorized(
        "KYB_LINK_UNAVAILABLE",
        "Tu sesión terminó. Abre otra vez el enlace que te enviaron. Mientras siga vigente, encontrarás lo que habías guardado.",
    )
    .with("session", "ended")
}

fn actor(request: &str) -> String {
    format!("kyb-request:{request}")
}

/// Someone from outside with an open session. Its transaction has no permission: everything it
/// may do is written here.
pub(crate) struct Visit<'c> {
    pub tx: Tx<'c>,
    pub request: Request,
    pub until: At,
}

impl<'c> Visit<'c> {
    /// Checks the session and everything it depends on, again in every transaction.
    pub fn enter(tx: &Tx<'c>, session: &str) -> Result<Self> {
        let row = tx.one(
            "SELECT r.tenant_id, r.request_id, r.revision, r.status, s.expires_at
             FROM kyb_portal_session s JOIN kyb_request_state r
                ON r.tenant_id = s.tenant_id AND r.request_id = s.request_id
             WHERE s.token_hash = ? AND s.closed_at IS NULL
               AND cpdi_utc_deadline(s.expires_at) > cpdi_utc_deadline(?)",
            (sha256(session.as_bytes()), tx.now()),
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
        )?;
        let (tenant, id, revision, status, until) = row.ok_or_else(ended)?;
        Self::check(tx, tenant, id, (revision, status), until)
    }

    fn check(
        tx: &Tx<'c>,
        tenant: String,
        id: String,
        state: (i64, Status),
        until: At,
    ) -> Result<Self> {
        let guest = tx.as_guest(&tenant, &actor(&id));
        let request = usable(&guest, &id, state).map_err(|error| {
            // A fault of Traza is not a bad link, and must not look like one.
            if error.status() >= 500 { error } else { denied() }
        })?;
        match request.standing(tx.now()) {
            Status::Revoked | Status::Expired => Err(denied()),
            _ => Ok(Self { tx: guest, request, until }),
        }
    }

    /// Fails once everything was handed in.
    pub fn open(&self) -> Result<()> {
        if self.request.status != Status::Submitted {
            return Ok(());
        }
        Err(Error::conflict("KYB_ALREADY_SUBMITTED", "Ya enviaste tus respuestas."))
    }
}

/// The request behind a link, while its case is open and whoever sent it may still ask.
fn usable(tx: &Tx, id: &str, state: (i64, Status)) -> Result<Request> {
    let request = request::load(tx, id, None)?;
    folder::visible(tx, &request.case_id)?;
    let (sender, _) = tx.member(&request.issued_by)?;
    if (request.revision, request.status) == state && sender.can("kyb:request") {
        Ok(request)
    } else {
        Err(denied())
    }
}

fn plausible(token: &str) -> Result<()> {
    if (40..=128).contains(&token.len()) { Ok(()) } else { Err(denied()) }
}

/// The visit a link opens, before anything is written.
fn knock<'c>(tx: &Tx<'c>, token: &str) -> Result<Visit<'c>> {
    let row = tx.one(
        "SELECT tenant_id, request_id, revision, status FROM kyb_request_state
         WHERE token_hash = ?",
        [sha256(token.as_bytes())],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
    )?;
    let (tenant, id, revision, status) = row.ok_or_else(denied)?;
    let visit = Visit::check(tx, tenant, id, (revision, status), tx.now())?;
    // After the submission only the sessions that were already open can see the receipt.
    if visit.request.status == Status::Submitted { Err(denied()) } else { Ok(visit) }
}

/// A new session and until when it lasts. The browser keeps it in a cookie of its own.
pub(crate) struct Session {
    pub token: String,
    pub until: At,
}

/// Trades a link for a session. `previous` is the session this browser already had, which the
/// new one replaces, so opening the same link many times never locks anyone out.
pub(crate) fn exchange(
    app: &App,
    who: &Actor,
    token: &str,
    previous: Option<&str>,
) -> Result<Session> {
    plausible(token)?;
    // Wrong links are refused without waiting for the only writer of the database.
    app.db.read(who, |tx| knock(tx, token).map(drop))?;
    app.db.write(who, |tx| {
        let Visit { tx, request: prior, .. } = knock(tx, token)?;
        let of = (tx.tenant()?, prior.request_id.as_str());
        tx.run(
            "DELETE FROM kyb_portal_session WHERE tenant_id = ?1 AND request_id = ?2
               AND (closed_at IS NOT NULL OR token_hash = ?3
                OR cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?4))",
            (of.0, of.1, previous.map(|token| sha256(token.as_bytes())), tx.now()),
        )?;
        let live = tx.count(
            "SELECT count(*) FROM kyb_portal_session WHERE tenant_id = ? AND request_id = ?",
            of,
        )?;
        if live >= MAX_SESSIONS || prior.open_count >= MAX_OPENS {
            return Err(Error::too_large(
                "KYB_SESSION_LIMIT",
                "Este enlace está abierto en demasiados lugares. Cierra los otros o vuelve a intentarlo en una hora.",
            ));
        }
        let mut next = chain::next(&tx, &prior)?;
        next.status = Status::Opened;
        next.first_opened_at = prior.first_opened_at.or(Some(tx.now()));
        next.last_opened_at = Some(tx.now());
        next.open_count += 1;
        let saved = request::save(&tx, &next)?;
        let session = Session { token: Pepper::token(), until: lasting(&tx, &saved) };
        tx.run(
            "INSERT INTO kyb_portal_session VALUES (?, ?, ?, ?, NULL)",
            (sha256(session.token.as_bytes()), of.0, of.1, session.until),
        )?;
        tx.audit(
            event("kyb.request_opened", "kyb:portal", &saved)
                .meta("open_count", saved.open_count)
                .meta("recipient_identity", "capability_holder_not_identified"),
        )?;
        Ok(session)
    })
}

fn lasting(tx: &Tx, request: &Request) -> At {
    request.expires_at.min(tx.now() + chrono::TimeDelta::minutes(SESSION_MINUTES))
}

/// Gives more time to a session that is being used. `None` while it still has plenty.
pub(crate) fn renew(app: &App, who: &Actor, session: &str) -> Result<Option<At>> {
    let ending = |visit: &Visit<'_>| {
        let left = *visit.until - *visit.tx.now();
        let more = lasting(&visit.tx, &visit.request) > visit.until;
        more && left < chrono::TimeDelta::minutes(SESSION_MINUTES / 2)
    };
    if !app.db.read(who, |tx| Ok(ending(&Visit::enter(tx, session)?)))? {
        return Ok(None);
    }
    app.db.write(who, |tx| {
        let visit = Visit::enter(tx, session)?;
        let until = lasting(&visit.tx, &visit.request);
        tx.run(
            "UPDATE kyb_portal_session SET expires_at = ? WHERE token_hash = ?",
            (until, sha256(session.as_bytes())),
        )?;
        Ok(Some(until))
    })
}

/// Ends a session. It always works, also for one that no longer existed.
pub(crate) fn close(tx: &Tx, session: &str) -> Result<()> {
    tx.run(
        "UPDATE kyb_portal_session SET closed_at = ? WHERE token_hash = ? AND closed_at IS NULL",
        (tx.now(), sha256(session.as_bytes())),
    )?;
    Ok(())
}
