//! The last day of a workspace: nobody can enter, its files go, and then everything it has in
//! the database, in one step with its receipt.

use traza_db::{Actor, Safe, Tx, erase};
use traza_kit::{Error, Result};
use traza_web::{App, Shared};

use super::{event, forget, letters, obstacles, receipt, waiting, who};
use crate::{letters::tame, workspace};

/// Takes the next step of every workspace whose day came. Closing one and erasing it are two
/// rounds, so that whatever was being answered meanwhile has already ended.
pub(crate) async fn run(app: Shared) -> Result<()> {
    let system = Actor::system("leaving");
    let due: Vec<(String, bool)> = app.db.read(&system, |tx| {
        tx.all(
            "SELECT tenant_id, closed_at IS NOT NULL FROM leaving
             WHERE closed_at IS NOT NULL OR due_at <= ? ORDER BY due_at",
            [tx.now()],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
    })?;
    for (tenant, closed) in due {
        let done = if closed { gone(&app, &tenant).await } else { close(&app, &tenant).await };
        if let Err(error) = done {
            // The next round tries again from where this one stopped.
            tracing::error!(tenant, %error, "workspace not erased");
        }
    }
    again(app).await
}

async fn close(app: &App, tenant: &str) -> Result<()> {
    let why = obstacles(app, tenant, true).await?;
    app.db.write(&Actor::system("leaving").within(tenant), |tx| {
        if !why.is_empty() {
            if forget(tx, tenant)? {
                tx.audit(event("workspace_stays", tenant).denied())?;
                letters::blocked(app, tx, &why)?;
            }
            return Ok(());
        }
        // It could have been stopped a moment ago.
        let sql = "UPDATE leaving SET closed_at = ? WHERE tenant_id = ? AND closed_at IS NULL";
        if tx.run(sql, (tx.now(), tenant))? > 0 {
            let sql = "UPDATE identity_tenant SET status = 'offboarded' WHERE tenant_id = ?";
            tx.run(sql, [tenant])?;
        }
        Ok(())
    })
}

/// On a thread of its own, because a big workspace takes a while.
async fn apart(work: impl FnOnce() -> Result<()> + Send + 'static) -> Result<()> {
    tokio::task::spawn_blocking(work).await.map_err(Error::internal)?
}

async fn gone(app: &Shared, tenant: &str) -> Result<()> {
    let (app, tenant) = (app.clone(), tenant.to_owned());
    apart(move || {
        let system = Actor::system("leaving").within(&tenant);
        // The files go first. If something stops here, the rows still say which ones there were.
        app.db.read(&system, |tx| files(&app, tx))?;
        app.db.write(&system, |tx| all(&app, tx, &tenant))?;
        app.db.checkpoint()
    })
    .await
}

fn files(app: &App, tx: &Tx) -> Result<()> {
    app.keepers().try_for_each(|keeper| keeper.erase(app, tx).map(drop))
}

fn all(app: &App, tx: &Tx, tenant: &str) -> Result<()> {
    let Some(leaving) = waiting(tx, tenant)? else { return Ok(()) };
    let name = workspace::name(tx, tenant)?;
    let known = receipt::Known {
        asked_by: who(tx, tenant, &leaving.asked_by)?,
        asked_at: leaving.asked_at,
        had: receipt::count(tx)?,
        token: Safe::of(&app.cfg.data).vault()?.unseal(&leaving.sealed)?,
        mark: mark(app, tenant),
        name,
    };
    let administrators: Vec<String> = tx.values(
        "SELECT m.email FROM identity_membership m
         JOIN identity_principal p ON p.principal_id = m.principal_id AND p.active = 1
         WHERE m.tenant_id = ? AND m.role = 'workspace_admin' ORDER BY m.joined_at",
        [tenant],
    )?;
    let records = rows(tx, tenant)?;
    let receipt = receipt::keep(tx, &known, records)?;
    let link = receipt::link(app, &known.token);
    let name = tame(&known.name, "tu espacio");
    letters::gone(app, tx, &administrators, &name, &link, receipt.copies)
}

/// Erases every row of a workspace, and the letters that its people got before anybody knew which
/// workspace they were from.
fn rows(tx: &Tx, tenant: &str) -> Result<u64> {
    tx.run(
        "DELETE FROM mail_letter WHERE tenant_id IS NULL AND recipient IN
            (SELECT email FROM identity_membership WHERE tenant_id = ?)",
        [tenant],
    )?;
    let erased = erase(tx, tenant)?;
    Ok(erased.iter().map(|(_, rows)| rows).sum())
}

/// Recognizes a workspace that is no longer here.
fn mark(app: &App, tenant: &str) -> String {
    app.pepper.mark(&format!("workspace:{tenant}"))
}

/// Erases again the workspaces that an old copy of the database brought back.
async fn again(app: Shared) -> Result<()> {
    let system = Actor::system("leaving");
    let back: Vec<String> = app.db.read(&system, |tx| {
        let marks: Vec<String> = tx.values("SELECT mark FROM leaving_receipt", [])?;
        if marks.is_empty() {
            return Ok(marks);
        }
        let here: Vec<String> = tx.values("SELECT tenant_id FROM identity_tenant", [])?;
        Ok(here.into_iter().filter(|tenant| marks.contains(&mark(&app, tenant))).collect())
    })?;
    if back.is_empty() {
        return Ok(());
    }
    apart(move || {
        for tenant in &back {
            let system = Actor::system("leaving").within(tenant);
            app.db.read(&system, |tx| files(&app, tx))?;
            app.db.write(&system, |tx| rows(tx, tenant))?;
            tracing::warn!("a restored copy had a workspace that was already erased");
        }
        app.db.checkpoint()
    })
    .await
}
