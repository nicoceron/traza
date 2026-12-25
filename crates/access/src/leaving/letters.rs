//! What the people of a workspace read by email when somebody asks to erase it.

use chrono::TimeDelta;
use traza_db::Tx;
use traza_kit::{At, Result};
use traza_mail::{Kind, Letter, Order, mailer};
use traza_web::{App, Obstacle};

use super::{DAYS, HERE, day, who};
use crate::{
    contact,
    letters::{Reader, readers, tame},
    workspace,
};

/// The name of the workspace of a transaction, fit for a letter.
fn name(tx: &Tx) -> Result<String> {
    Ok(tame(&workspace::name(tx, tx.tenant()?)?, "tu espacio"))
}

/// Whether its people can still enter.
fn open(tx: &Tx) -> Result<bool> {
    let sql = "SELECT 1 FROM identity_tenant WHERE tenant_id = ? AND status = 'active'";
    tx.exists(sql, [tx.tenant()?])
}

/// Writes to everybody. Nobody can choose not to know this.
fn all(app: &App, tx: &Tx, what: &str, write: impl Fn(&Reader) -> Letter) -> Result<()> {
    let Some(mailer) = mailer(app) else { return Ok(()) };
    let reason = format!("Te escribimos porque tienes acceso a {} en Traza.", name(tx)?);
    for reader in readers(tx)? {
        let order = Order {
            kind: Kind::Account,
            to: &reader.address,
            about: format!("{what}:{}:{}", tx.now().stamp(), reader.principal),
            until: tx.now() + TimeDelta::days(DAYS),
            tenant: Some(tx.tenant()?),
        };
        mailer.queue(tx, &order, &write(&reader).because(reason.clone()))?;
    }
    Ok(())
}

/// `receipt` is only for whoever asked. Later it opens the proof.
pub(super) fn asked(app: &App, tx: &Tx, by: &str, due: At, receipt: &str) -> Result<()> {
    let who = tame(&who(tx, tx.tenant()?, by)?, "Alguien");
    let (name, due, open) = (name(tx)?, day(due), open(tx)?);
    let here = app.cfg.link(HERE);
    let until = if open { " Hasta ese día todo funciona igual." } else { "" };
    all(app, tx, "leaving", |reader| {
        let letter = Letter::new(format!("{name} se borra de Traza el {due}"))
            .text(format!("{who} pidió borrar todo lo que guarda {name}.{until}"));
        if !open {
            let to = contact(app).map(|address| format!(" a {address}")).unwrap_or_default();
            letter.text(format!(
                "El espacio está cerrado y nadie puede entrar. Si no debe borrarse, escribe antes{to}."
            ))
        } else if reader.principal == by {
            letter
                .text("Guarda este correo. Con este enlace ves cuánto falta y, cuando termine, el comprobante.")
                .button("Ver cómo va", receipt)
        } else if reader.admin {
            letter
                .text("Si no debe borrarse, puedes detenerlo antes.")
                .button("Ver el borrado", &here)
        } else {
            letter
                .text("Si necesitas algo de lo que está ahí, pídelo antes a quien administra el espacio.")
                .button("Abrir Traza", app.cfg.link("/"))
        }
    })
}

pub(super) fn stopped(app: &App, tx: &Tx, by: &str) -> Result<()> {
    let (name, who) = (name(tx)?, tame(&who(tx, tx.tenant()?, by)?, "Alguien"));
    let open = open(tx)?;
    all(app, tx, "staying", |_| {
        let letter = Letter::new(format!("{name} ya no se borra"))
            .text(format!("{who} detuvo el borrado. Todo sigue como estaba."));
        if open { letter.button("Abrir Traza", app.cfg.link("/")) } else { letter }
    })
}

/// The day came and something did not let it happen.
pub(super) fn blocked(app: &App, tx: &Tx, why: &[Obstacle]) -> Result<()> {
    let (name, open) = (name(tx)?, open(tx)?);
    all(app, tx, "staying", |_| {
        let letter = Letter::new(format!("{name} no se borró"));
        let letter = why.iter().fold(letter, |letter, one| letter.text(one.text.clone()));
        let letter = letter.text(
            "El espacio sigue como estaba. Cuando eso esté resuelto pueden pedirlo otra vez.",
        );
        if open { letter.button("Ver el espacio", app.cfg.link(HERE)) } else { letter }
    })
}

/// Tells those who administered it that nothing is left, with the link of the proof. This letter
/// belongs to no workspace and is forgotten as soon as it goes.
pub(super) fn gone(
    app: &App,
    tx: &Tx,
    to: &[String],
    name: &str,
    receipt: &str,
    copies: At,
) -> Result<()> {
    let Some(mailer) = mailer(app) else { return Ok(()) };
    let letter = Letter::new(format!("Borramos {name} de Traza"))
        .text(format!(
            "Ya no queda nada de ese espacio. Las copias de respaldo que lo tenían se borran el {}.",
            day(copies)
        ))
        .button("Ver el comprobante", receipt)
        .because("Te escribimos porque administrabas ese espacio.");
    for address in to {
        let order = Order {
            kind: Kind::Goodbye,
            to: address,
            about: format!("gone:{}:{address}", tx.now().stamp()),
            until: tx.now() + TimeDelta::days(DAYS),
            tenant: None,
        };
        mailer.queue(tx, &order, &letter)?;
    }
    Ok(())
}
