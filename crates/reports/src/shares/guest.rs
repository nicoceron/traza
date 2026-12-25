//! The side of whoever holds a link.
//!
//! Opening a link gives this browser a session of its own, which lasts while the report is on
//! the screen. A link that is wrong, that ended or that someone withdrew always gets the same
//! answer, so nobody learns anything by trying.

use chrono::TimeDelta;
use serde::Serialize;
use traza_db::{Actor, Pepper, Tx};
use traza_kit::{At, Error, Result, sha256};
use traza_web::App;

use super::{Extract, Kind, ROW, Share, SharedFile, event, guest_id, links::alive, read, row};
use crate::issued::{self, Copy, State};

/// Minutes a session lasts without being used.
const MINUTES: i64 = 10;
/// Sessions of one link that may be open at once.
const MOST: i64 = 50;

/// All that the holder of a link learns about it.
#[derive(Debug, Clone, Serialize)]
pub struct SharedView {
    pub derivative: Option<Extract>,
    pub title: String,
    pub case_revision: i64,
    pub report_version: i64,
    pub artifacts: Vec<SharedFile>,
    pub expires_at: At,
    pub offline_copy_notice: &'static str,
}

/// A session and until when it lasts. The browser keeps it in a cookie of its own.
pub(crate) struct Session {
    pub token: String,
    pub until: At,
}

/// Every reason to refuse a link, as one answer.
fn denied() -> Error {
    Error::unauthorized(
        "SHARE_UNAVAILABLE",
        "Este enlace no abre. Puede estar incompleto, haber vencido o haberse retirado.",
    )
}

/// This browser has no open session, or it is over. Opening the link again gives another one.
pub(crate) fn ended() -> Error {
    Error::unauthorized(
        "SHARE_UNAVAILABLE",
        "El informe se cerró en este navegador. Abre otra vez el enlace que te enviaron.",
    )
    .with("session", "ended")
}

/// Someone from outside with a link that opens. Its transaction has no permission: everything
/// it may do is written here.
pub(crate) struct Visit<'c> {
    pub tx: Tx<'c>,
    pub share: Share,
    state: State,
    until: At,
}

impl<'c> Visit<'c> {
    /// Checks the session and everything the link depends on, again in every transaction.
    pub fn enter(tx: &Tx<'c>, session: &str) -> Result<Self> {
        let known: Option<(String, At)> = tx.one(
            "SELECT share_id, expires_at FROM lifecycle_share_session WHERE token_hash = ?
               AND revoked_at IS NULL AND cpdi_utc_deadline(expires_at) > cpdi_utc_deadline(?)",
            (sha256(session), tx.now()),
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let (share, until) = known.ok_or_else(ended)?;
        Self::find(tx, "share_id", &share, until)
    }

    /// The visit that the secret of a link opens.
    fn knock(tx: &Tx<'c>, secret: &str) -> Result<Self> {
        Self::find(tx, "token_hash", &sha256(secret), tx.now())
    }

    fn find(tx: &Tx<'c>, column: &str, value: &str, until: At) -> Result<Self> {
        let found = tx.one(&format!("{ROW} WHERE {column} = ?"), [value], row)?;
        let share = read(found.ok_or_else(denied)?)?;
        if share.revoked_at.is_some() || share.expires_at <= tx.now() {
            return Err(denied());
        }
        let guest = tx.as_guest(&share.tenant_id, &guest_id(&share));
        match alive(&guest, &share) {
            Ok(state) => Ok(Self { tx: guest, share, state, until }),
            // A fault of Traza is not a bad link, and must not look like one.
            Err(error) if error.status() >= 500 => Err(error),
            Err(_) => Err(denied()),
        }
    }

    pub fn view(&self) -> SharedView {
        let share = &self.share;
        SharedView {
            derivative: share.derivative.clone(),
            title: share.title.clone(),
            case_revision: share.case_revision,
            report_version: share.report_version,
            artifacts: share.artifacts.clone(),
            expires_at: share.expires_at,
            offline_copy_notice: "Las copias descargadas no se pueden recuperar cuando el enlace vence o se retira.",
        }
    }

    fn file(&self, kind: Kind) -> Result<issued::ReportFile> {
        if self.share.artifacts.iter().any(|file| file.kind == kind) {
            return issued::open::file(&self.state, kind.into());
        }
        Err(Error::missing("SHARE_ARTIFACT_NOT_FOUND", "Este enlace no incluye ese archivo."))
    }

    fn lasting(&self) -> At {
        self.share.expires_at.min(self.tx.now() + TimeDelta::minutes(MINUTES))
    }
}

/// Trades the secret of a link for a session. `previous` is the one this browser already had,
/// which the new one replaces.
pub(crate) fn exchange(
    app: &App,
    who: &Actor,
    secret: &str,
    previous: Option<&str>,
) -> Result<(SharedView, Session)> {
    if !(40..=128).contains(&secret.len()) {
        return Err(denied());
    }
    // Wrong links are refused without waiting for the only writer of the database.
    app.db.read(who, |tx| Visit::knock(tx, secret).map(drop))?;
    app.db.write(who, |tx| {
        let visit = Visit::knock(tx, secret)?;
        if let Some(previous) = previous {
            close(tx, previous)?;
        }
        let (tx, id) = (&visit.tx, &*visit.share.share_id);
        tx.run(
            "DELETE FROM lifecycle_share_session WHERE token_hash IN (
                SELECT token_hash FROM lifecycle_share_session WHERE share_id = ?
                   AND (revoked_at IS NOT NULL
                     OR cpdi_utc_deadline(expires_at) <= cpdi_utc_deadline(?)) LIMIT 100)",
            (id, tx.now()),
        )?;
        let live =
            tx.count("SELECT count(*) FROM lifecycle_share_session WHERE share_id = ?", [id])?;
        if live >= MOST {
            return Err(Error::invalid(
                "SHARE_SESSION_LIMIT",
                "Este informe está abierto en demasiados lugares. Espera unos minutos y abre otra vez el enlace.",
            ));
        }
        let session = Session { token: Pepper::token(), until: visit.lasting() };
        tx.run(
            "INSERT INTO lifecycle_share_session VALUES (?, ?, ?, NULL)",
            (sha256(&session.token), id, session.until),
        )?;
        tx.audit(
            event("report_share_exchanged", &visit.share).meta("recipient_identity", UNKNOWN),
        )?;
        Ok((visit.view(), session))
    })
}

/// Nobody proves who they are to open a link, and the history must not suggest otherwise.
const UNKNOWN: &str = "capability_holder_not_identified";

/// Gives more time to a session that is being used. `None` while it still has plenty.
pub(crate) fn renew(app: &App, who: &Actor, session: &str) -> Result<Option<At>> {
    let ending = |visit: &Visit<'_>| {
        let left = *visit.until - *visit.tx.now();
        visit.lasting() > visit.until && left < TimeDelta::minutes(MINUTES / 2)
    };
    if !app.db.read(who, |tx| Ok(ending(&Visit::enter(tx, session)?)))? {
        return Ok(None);
    }
    app.db.write(who, |tx| {
        let until = Visit::enter(tx, session)?.lasting();
        tx.run(
            "UPDATE lifecycle_share_session SET expires_at = ? WHERE token_hash = ?",
            (until, sha256(session)),
        )?;
        Ok(Some(until))
    })
}

/// One of the shared files, exactly as it was when the link was made.
pub(crate) fn open(app: &App, who: &Actor, session: &str, kind: Kind) -> Result<Copy> {
    let file = app.db.read(who, |tx| Visit::enter(tx, session)?.file(kind))?;
    let bytes = issued::open::read(app, &file).map_err(|_| {
        Error::unavailable(
            "SHARE_ARTIFACT_INTEGRITY",
            "El archivo no pasó la revisión, así que no se entrega. Avísale a quien te lo compartió.",
        )
    })?;
    // The file was read outside a transaction, so the link is checked again before it goes out.
    app.db.write(who, |tx| {
        let visit = Visit::enter(tx, session)?;
        if visit.file(kind)? != file {
            return Err(denied());
        }
        let share = &visit.share;
        visit.tx.audit(
            event("report_shared_artifact_accessed", share)
                .meta("artifact_kind", kind)
                .meta("report_id", &share.report_id)
                .meta("recipient_identity", UNKNOWN),
        )
    })?;
    Ok(Copy { kind: kind.into(), sha256: file.artifact_hash.hex_digest, bytes })
}

/// Ends a session. It always works, also for one that no longer existed.
pub(crate) fn close(tx: &Tx, session: &str) -> Result<()> {
    tx.run(
        "UPDATE lifecycle_share_session SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
        (tx.now(), sha256(session)),
    )?;
    Ok(())
}
