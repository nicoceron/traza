//! What someone who answers for the plan of a workspace should know without coming in: that the
//! days of trial or a payment are ending, that a payment failed, and that a limit is near.

use chrono::TimeDelta;
use traza_db::{Actor, Tx};
use traza_kit::{At, Month, Result, fmt, time};
use traza_mail::{Kind, Letter, Order, mailer};
use traza_web::{App, Shared};

use super::{
    reader::{Reader, What, readers},
    tame,
};
use crate::{
    billing::{self, Account},
    plan::{
        Measure, Use, amount,
        meter::{self, Allowance},
        term::{self, Basis, State, Term},
        thing,
    },
    workspace,
};

/// Days before the end of the trial, and of a period paid with an invoice, which takes longer to
/// renew.
const TRIAL: TimeDelta = TimeDelta::days(3);
const INVOICE: TimeDelta = TimeDelta::days(15);
/// Days before a workspace whose payment failed can only read.
const LAST: TimeDelta = TimeDelta::days(2);
/// How long something that already happened is still news.
const FRESH: TimeDelta = TimeDelta::days(3);
/// Percentage of a limit from which it deserves a letter.
const NEAR: f64 = 80.0;

/// Something that deserves a letter.
struct Notice {
    /// What makes it the only one of its kind.
    about: String,
    letter: Letter,
    to: To,
    until: At,
}

/// Who should know.
#[derive(Clone, Copy, PartialEq, Eq)]
enum To {
    /// Whoever pays, always.
    Payer,
    /// Those who administer the workspace and want to know.
    Admins,
}

/// Writes the letters that are due in every workspace that pays for itself.
pub(crate) async fn run(app: Shared) -> Result<()> {
    if mailer(&app).is_none() {
        return Ok(());
    }
    let system = Actor::system("account-letters");
    let sql = "SELECT b.tenant_id FROM billing_workspace b
               JOIN identity_tenant t ON t.tenant_id = b.tenant_id AND t.status = 'active'";
    let tenants: Vec<String> = app.db.read(&system, |tx| tx.values(sql, []))?;
    for tenant in tenants {
        let system = Actor::system("account-letters").within(&tenant);
        // Looking does not stop anybody, so a transaction that writes waits for something to say.
        let done = app.db.read(&system, |tx| notices(tx, &app)).and_then(|due| {
            if due.is_empty() { Ok(()) } else { app.db.write(&system, |tx| send(tx, &app)) }
        });
        if let Err(error) = done {
            tracing::error!(tenant, %error, "account letters not written");
        }
    }
    Ok(())
}

fn send(tx: &Tx, app: &App) -> Result<()> {
    let (Some(mailer), Some(account)) = (mailer(app), billing::account(tx, tx.tenant()?)?) else {
        return Ok(());
    };
    let readers = readers(tx)?;
    let name = tame(&workspace::name(tx, &account.tenant)?, "tu espacio");
    for notice in notices(tx, app)? {
        let wants = |reader: &&Reader| match notice.to {
            To::Payer => reader.principal == account.owner,
            To::Admins => reader.admin && reader.account,
        };
        for reader in readers.iter().filter(wants) {
            let letter = match notice.to {
                To::Payer => notice.letter.clone().because(format!(
                    "Te escribimos porque pagas la suscripción de {name} en Traza."
                )),
                To::Admins => notice
                    .letter
                    .clone()
                    .because(format!("Te escribimos porque administras {name} en Traza."))
                    .stop(reader.stop_link(app, What::Account)),
            };
            let order = Order {
                kind: Kind::Account,
                to: &reader.address,
                about: format!("{}:{}", notice.about, reader.principal),
                until: notice.until,
                tenant: Some(&account.tenant),
            };
            mailer.queue(tx, &order, &letter)?;
        }
    }
    Ok(())
}

/// What there is to say of the workspace of this transaction. The queue drops what was already
/// said.
fn notices(tx: &Tx, app: &App) -> Result<Vec<Notice>> {
    let Some(account) = billing::account(tx, tx.tenant()?)? else { return Ok(Vec::new()) };
    let name = tame(&workspace::name(tx, &account.tenant)?, "tu espacio");
    let best = term::best(tx, &account.tenant)?;
    let mut all = Vec::new();
    match &best {
        Some(term) => all.extend(ending(app, &account, &name, term, tx.now())),
        None => all.extend(over(tx, app, &account, &name)?),
    }
    all.extend(limits(tx, app, &account)?);
    // Repeating the same work every hour would fill the history of the database with nothing.
    let mut new = Vec::new();
    for notice in all {
        let said = "SELECT 1 FROM mail_letter WHERE about LIKE ? || ':%'";
        if !tx.exists(said, [&notice.about])? {
            new.push(notice);
        }
    }
    Ok(new)
}

fn day(at: At) -> String {
    time::date(at.local_date())
}

/// What is about to end, or a payment that failed.
fn ending(app: &App, account: &Account, name: &str, term: &Term, now: At) -> Option<Notice> {
    let (until, left) = (term.until(), term.until() - now);
    let (tenant, plan) = (&account.tenant, &term.tier.plan().name);
    let plans = app.cfg.link("/suscripcion#planes");
    let here = app.cfg.link("/suscripcion");
    let notice = |what: &str, to: To, letter: Letter| {
        let about = format!("{what}:{tenant}:{}", until.stamp());
        Some(Notice { about, letter, to, until })
    };
    match (term.basis, term.state) {
        (_, State::Late) if left <= LAST => {
            let letter = Letter::new(format!("{name} queda en modo de lectura el {}", day(until)))
                .text("El pago sigue sin pasar. Desde ese día tu equipo puede leer todo lo guardado, pero no guardar nada nuevo.")
                .button("Arreglar el pago", here);
            notice("late-last", To::Payer, letter)
        }
        (_, State::Late) => {
            let letter = Letter::new("El pago de Traza no pasó")
                .text(format!(
                    "No se pudo cobrar la suscripción de {name}. Arréglalo antes del {} para que tu equipo siga guardando trabajo.",
                    day(until)
                ))
                .button("Arreglar el pago", here);
            notice("late", To::Payer, letter)
        }
        (Basis::Trial, _) if left <= TRIAL => {
            let letter = Letter::new(format!("La prueba de Traza termina el {}", day(until)))
                .text(format!(
                    "Hasta ese día {name} tiene completo el plan {plan}. Después no se borra nada y todo se puede leer. Para seguir guardando trabajo eliges un plan."
                ))
                .button("Ver los planes", plans);
            notice("trial", To::Admins, letter)
        }
        (Basis::Invoice, _) if left <= INVOICE => {
            let letter = Letter::new(format!("El plan de {name} termina el {}", day(until)))
                .text(format!(
                    "El plan {plan} se pagó con factura y llega hasta ese día. Escríbenos desde Ayuda si quieres renovarlo así, o suscríbete con tarjeta."
                ))
                .button("Ver la suscripción", here);
            notice("invoice", To::Admins, letter)
        }
        _ => None,
    }
}

/// A plan that has just ended.
fn over(tx: &Tx, app: &App, account: &Account, name: &str) -> Result<Option<Notice>> {
    let Some(term) = term::last(tx, &account.tenant)? else { return Ok(None) };
    let (until, now) = (term.until(), tx.now());
    if until > now || until + FRESH <= now {
        return Ok(None);
    }
    let subject = match term.basis {
        Basis::Trial => "Terminó la prueba de Traza".to_owned(),
        Basis::Card | Basis::Invoice => format!("Terminó el plan de {name}"),
    };
    let letter = Letter::new(subject)
        .text(format!(
            "Todo lo que guardó {name} sigue ahí y se puede leer y descargar. Para guardar algo nuevo elige un plan."
        ))
        .text("Mientras decides puedes seguir una entidad por correo.")
        .button("Elegir un plan", app.cfg.link("/suscripcion#planes"));
    let about = format!("over:{}:{}", account.tenant, until.stamp());
    Ok(Some(Notice { about, letter, to: To::Admins, until: now + FRESH }))
}

/// Limits that are near or were reached this month. People and what is followed are left out:
/// whoever fills those sees it when they do.
fn limits(tx: &Tx, app: &App, account: &Account) -> Result<Vec<Notice>> {
    let Allowance::Plan(plan) = meter::allowance(tx)? else { return Ok(Vec::new()) };
    let month = Month::of(tx.now());
    let counted = |one: &Use| {
        !matches!(one.what, Measure::People | Measure::Watched)
            && one.most.is_some_and(|most| most > 0)
            && one.share() >= NEAR
    };
    let one = |one: Use| {
        let full = one.left() == Some(0);
        let when = if one.what.monthly() { " este mes" } else { "" };
        let again = one.what.monthly().then(|| {
            format!(" El conteo vuelve a empezar el {}.", time::date(month.ends().local_date()))
        });
        let (used, most) = (one.used, one.most.unwrap_or_default());
        let of = match one.what {
            Measure::Files => fmt::bytes(used as u64),
            _ => fmt::int(used),
        };
        let (subject, text) = if full {
            (
                format!("Se acabó el cupo de {}{when}", thing(one.what)),
                format!(
                    "El plan {} incluye {}. Lo demás sigue funcionando y no se cobra nada extra.",
                    plan.name,
                    amount(one.what, most)
                ),
            )
        } else {
            (
                format!("Van {of} de {}{when}", amount(one.what, most)),
                format!(
                    "Cuando se acabe el cupo de {} se detiene solo ese uso. No se borra nada ni se cobra de más.",
                    thing(one.what)
                ),
            )
        };
        let letter = Letter::new(subject)
            .text(format!("{text}{}", again.unwrap_or_default()))
            .button("Ver los planes", app.cfg.link("/suscripcion"));
        let level = if full { 100 } else { 80 };
        Notice {
            about: format!("limit-{level}:{}:{}:{month}", account.tenant, one.what),
            letter,
            to: To::Admins,
            until: month.ends(),
        }
    };
    Ok(meter::uses(tx)?.into_iter().filter(counted).map(one).collect())
}
