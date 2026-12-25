//! Erasing a whole workspace. Somebody asks for it, everything goes on working for a week in case
//! they change their mind, and then nothing is left but a receipt that only its link opens.

mod day;
mod letters;
pub(crate) mod receipt;

use chrono::TimeDelta;
use traza_db::{Actor, Pepper, Safe, Tx};
use traza_kit::{At, Error, Result, sha256, text::fold, time};
use traza_web::{App, News, Obstacle, Via, Viewer};

use crate::{billing::Billing, local::TENANT, workspace};

pub(crate) use day::run;

/// Days in which anybody who administers the workspace can stop it.
pub const DAYS: i64 = 7;
/// Where the pages of a workspace say it and stop it.
pub(crate) const HERE: &str = "/ajustes/espacio";

/// A workspace that waits for its last day.
#[derive(Debug, Clone)]
pub(crate) struct Leaving {
    pub asked_by: String,
    pub asked_at: At,
    pub due: At,
    /// Whether its people can still enter.
    pub open: bool,
    sealed: String,
}

impl Leaving {
    /// Address of the receipt, which until then says how long there is left.
    pub fn link(&self, app: &App) -> Result<String> {
        Ok(receipt::link(app, &Safe::of(&app.cfg.data).vault()?.unseal(&self.sealed)?))
    }
}

/// Whether a workspace can be erased from its own pages. The one of whoever keeps the
/// installation is the installation itself.
pub(crate) fn can_leave(app: &App, tenant: &str) -> bool {
    !app.cfg.local() && tenant != TENANT
}

pub(crate) fn waiting(tx: &Tx, tenant: &str) -> Result<Option<Leaving>> {
    let sql = "SELECT l.asked_by, l.asked_at, l.due_at, t.status = 'active', l.sealed_token
               FROM leaving l JOIN identity_tenant t ON t.tenant_id = l.tenant_id
               WHERE l.tenant_id = ?";
    tx.one(sql, [tenant], |row| {
        Ok(Leaving {
            asked_by: row.get(0)?,
            asked_at: row.get(1)?,
            due: row.get(2)?,
            open: row.get(3)?,
            sealed: row.get(4)?,
        })
    })
}

/// A subscription that would go on charging when nobody could enter to cancel it. With `now`
/// the payment service is asked again, even if it has just answered.
pub async fn renewing(app: &App, tenant: &str, now: bool) -> Result<Option<Obstacle>> {
    Ok(Billing::renews(app, tenant, now).await?.then(|| Obstacle {
        text: "La suscripción todavía se renueva. Primero cancélala en Pagos y recibos.".into(),
        href: "/suscripcion".into(),
        action: "Ir a la suscripción",
    }))
}

/// What has to be solved before a workspace is erased.
pub(crate) async fn obstacles(app: &App, tenant: &str, now: bool) -> Result<Vec<Obstacle>> {
    let mut found: Vec<Obstacle> = renewing(app, tenant, now).await?.into_iter().collect();
    let system = Actor::system("leaving").within(tenant);
    app.db.read(&system, |tx| {
        for keeper in app.keepers() {
            found.extend(keeper.obstacles(app, tx)?);
        }
        Ok(())
    })?;
    Ok(found)
}

/// Starts the days of notice of a workspace. `typed` is its name, written again by whoever asks.
/// Asking twice is the same as asking once.
pub(crate) fn ask(app: &App, tx: &Tx, tenant: &str, typed: &str) -> Result<()> {
    if !can_leave(app, tenant) {
        return Err(Error::forbidden(
            "WORKSPACE_STAYS",
            "El espacio de quien opera la instalación no se borra desde aquí.",
        ));
    }
    let plain = |name: &str| fold(&name.split_whitespace().collect::<Vec<_>>().join(" "));
    if plain(typed) != plain(&workspace::name(tx, tenant)?) {
        return Err(Error::validation(Some("name".into()), "WORKSPACE_NAME_MISMATCH"));
    }
    if waiting(tx, tenant)?.is_some() {
        return Ok(());
    }
    let (by, token) = (tx.principal_id()?.to_owned(), Pepper::token());
    let sealed = Safe::of(&app.cfg.data).vault()?.seal(&token)?;
    let due = tx.now() + TimeDelta::days(DAYS);
    tx.run(
        "INSERT INTO leaving (tenant_id, asked_by, asked_at, due_at, token_hash, sealed_token)
         VALUES (?, ?, ?, ?, ?, ?)",
        (tenant, &by, tx.now(), due, sha256(&token), &sealed),
    )?;
    let own = tx.as_system(tenant)?;
    own.audit(event("workspace_leaving", tenant).meta("asked_by", &by).meta("due_at", due))?;
    letters::asked(app, &own, &by, due, &receipt::link(app, &token))
}

/// Everything stays as it was. Whoever was told that it would go is told that it does not.
pub(crate) fn stop(app: &App, tx: &Tx, tenant: &str) -> Result<()> {
    let by = tx.principal_id()?.to_owned();
    let own = tx.as_system(tenant)?;
    if forget(&own, tenant)? {
        own.audit(event("workspace_stays", tenant).meta("stopped_by", &by))?;
        letters::stopped(app, &own, &by)?;
    }
    Ok(())
}

fn forget(tx: &Tx, tenant: &str) -> Result<bool> {
    Ok(tx.run("DELETE FROM leaving WHERE tenant_id = ? AND closed_at IS NULL", [tenant])? > 0)
}

fn event(kind: &str, tenant: &str) -> traza_db::Event {
    traza_db::Event::new(kind, "membership:manage", "tenant", tenant).reason("workspace_leaving")
}

/// Adds to whoever calls that their workspace has its days counted. It matters more than what
/// the pages say about its plan.
pub(crate) fn tell(app: &App, viewer: Viewer) -> Viewer {
    let tenant = viewer.tenant.as_deref().filter(|_| viewer.via == Via::Session);
    let Some(tenant) = tenant.filter(|tenant| *tenant != TENANT) else { return viewer };
    let found = app.db.read(&Actor::public("leaving"), |tx| waiting(tx, tenant));
    let Ok(Some(leaving)) = found else { return viewer };
    let news = News {
        text: format!("Este espacio se borra el {}.", day(leaving.due)),
        href: HERE,
        action: if viewer.can("membership:manage") { "Detener el borrado" } else { "Saber más" },
    };
    Viewer { news: Some(news), ..viewer }
}

/// Somebody of a workspace, or the service when whoever keeps it did it for them.
pub(crate) fn who(tx: &Tx, tenant: &str, principal: &str) -> Result<String> {
    let own = tx.exists(
        "SELECT 1 FROM identity_principal WHERE principal_id = ? AND tenant_id = ?",
        (principal, tenant),
    )?;
    if own { tx.name_of(principal) } else { Ok("Quien opera Traza".into()) }
}

/// The day of an instant, as people write it.
pub(crate) fn day(at: At) -> String {
    time::date(at.local_date())
}
