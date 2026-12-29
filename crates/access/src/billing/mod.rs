//! The subscription of a hosted workspace, through Polar. Traza never sees a card. What Polar
//! says is kept with the workspace, so its limits do not depend on asking again.

pub(crate) mod clients;
mod notice;
mod polar;
mod standing;

use std::{
    collections::{HashMap, VecDeque},
    sync::Arc,
    time::{Duration, Instant},
};

use chrono::TimeDelta;
use parking_lot::Mutex;
use traza_db::{Actor, Db, Tx};
use traza_kit::{At, Error, Result, time};
use traza_net::Partner;
use traza_web::{App, News, Shared, Via, Viewer};

use crate::{
    local::TENANT,
    plan::{
        Every,
        term::{self, Basis, Next, State, Term, Tier},
    },
    settings::Polar,
};

pub(crate) use polar::Listed;
pub(crate) use standing::{Standing, Status, offer};

/// Days before a plan ends in which every page says so.
const NOTICE: TimeDelta = TimeDelta::days(3);

/// The billing record of a workspace. Only the ones that someone opened by themselves have one.
#[derive(Debug, Clone)]
pub(crate) struct Account {
    pub tenant: String,
    pub owner: String,
    pub external: String,
    pub checkout: Option<String>,
    pub attempt: Option<At>,
    pub email: String,
}

/// A subscription that works, or that waits for its payment.
#[derive(Debug, Clone)]
pub(crate) struct Card {
    /// Its name in Polar.
    pub id: String,
    pub tier: Tier,
    pub every: Every,
    pub state: State,
    pub starts: At,
    pub ends: At,
    pub late: Option<At>,
    pub canceling: bool,
    pub next: Option<Next>,
}

impl Card {
    /// One that works counts before one that waits, and then the one that lasts longest.
    fn beats(&self, other: &Self) -> bool {
        let rank = |card: &Self| (card.state == State::Active, card.ends);
        rank(self) > rank(other)
    }

    /// The same as it is kept with the workspace. `earlier` knows since when a payment fails.
    fn term(&self, earlier: Option<&Term>) -> Term {
        let waiting = earlier.filter(|term| term.state == State::Late).and_then(|term| term.late);
        let late =
            (self.state == State::Late).then(|| waiting.or(self.late).unwrap_or_else(At::now));
        Term {
            basis: Basis::Card,
            tier: self.tier,
            every: Some(self.every),
            state: self.state,
            starts: self.starts,
            ends: self.ends,
            late,
            canceling: self.canceling,
            next: self.next.clone(),
            note: None,
        }
    }
}

/// What Polar says of a workspace.
#[derive(Debug, Clone, Default)]
pub(crate) struct Said {
    pub card: Option<Card>,
    /// It has been a customer, so its receipts and its card can be managed there.
    pub portal: bool,
    /// Something of it can still charge, so another subscription must not start.
    pub pending: bool,
}

#[derive(Clone)]
struct Known {
    said: Said,
    until: Instant,
}

#[derive(Default)]
struct Memory {
    /// Goes up with each notice, so an answer that was on its way when it came is not kept.
    epoch: u64,
    known: HashMap<String, Known>,
    /// Workspaces being asked about in the background.
    asking: Vec<String>,
    notices: VecDeque<(Instant, String)>,
}

#[derive(Clone)]
pub struct Billing(Arc<Inner>);

struct Inner {
    cfg: Polar,
    db: Db,
    partner: Partner,
    /// For a change of plan, which charges a card before it answers.
    patient: Partner,
    memory: Mutex<Memory>,
    /// Whether the seller account can charge today, and until when that answer is good.
    sales: tokio::sync::Mutex<Option<(Instant, bool)>>,
}

pub(crate) fn unavailable() -> Error {
    Error::unavailable(
        "BILLING_UNAVAILABLE",
        "No se pudo consultar la suscripción. Intenta de nuevo en unos minutos.",
    )
}

fn required() -> Error {
    Error::forbidden(
        "SUBSCRIPTION_REQUIRED",
        "Este espacio no tiene un plan activo. Elige uno para guardar cambios.",
    )
}

pub(crate) fn account(tx: &Tx, tenant: &str) -> Result<Option<Account>> {
    tx.one(
        "SELECT b.owner_id, b.external_id, b.checkout_id, b.attempt_at, m.email, b.tenant_id
         FROM billing_workspace b
         JOIN identity_membership m ON m.principal_id = b.owner_id AND m.tenant_id = b.tenant_id
         WHERE b.tenant_id = ?",
        [tenant],
        |row| {
            Ok(Account {
                owner: row.get(0)?,
                external: row.get(1)?,
                checkout: row.get(2)?,
                attempt: row.get(3)?,
                email: row.get(4)?,
                tenant: row.get(5)?,
            })
        },
    )
}

/// Whether a workspace pays for itself, and so has a plan. The operator pays for the others.
pub(crate) fn charged(tx: &Tx, tenant: &str) -> Result<bool> {
    let sql = "SELECT 1 FROM billing_workspace WHERE tenant_id = ?";
    Ok(tenant != TENANT && tx.exists(sql, [tenant])?)
}

/// Changes that never wait for a payment: paying, leaving, asking for help, and taking access
/// away from people and keys. A report shared by someone else and the files they ask for belong
/// to another workspace, which answers for its own subscription.
fn free(path: &str) -> bool {
    const START: [&str; 25] = [
        "/entrar",
        "/salir",
        "/empezar",
        // Keys that a program already had, and saying no to one that asks.
        "/oauth/",
        "/conectar/cancelar",
        "/correos/",
        "/ajustes/correos",
        "/ajustes/espacio",
        "/lifecycle/cerrar",
        "/suscripcion",
        "/team/personas/",
        "/team/espacios",
        "/shared",
        "/submit",
        "/sugerencias",
        "/support",
        // One public body can be followed without a plan, and the rest left.
        "/work/siguiendo",
        "/v1/auth/",
        "/v1/billing/",
        "/v1/identity/members/",
        "/v1/lifecycle/workspace/",
        "/v1/shared/",
        "/v1/submissions/",
        "/v1/support/",
        "/api/polar/",
    ];
    const TAKE_AWAY: [(&str, &str); 5] = [
        ("/team/invitaciones/", "/retirar"),
        ("/integrations/", "/revocar"),
        ("/integrations/agentes/", "/desconectar"),
        ("/v1/identity/invites/", "/revoke"),
        ("/v1/service-accounts/", "/revoke"),
    ];
    START.iter().any(|start| path.starts_with(start))
        || TAKE_AWAY.iter().any(|(start, end)| path.starts_with(start) && path.ends_with(end))
}

/// A workspace that pays for itself.
struct Payer {
    account: Account,
    /// What it has today, by what is already kept.
    best: Option<Term>,
}

impl Payer {
    fn find(app: &App, tenant: Option<&str>) -> Result<Option<Self>> {
        let Some(tenant) = tenant.filter(|tenant| *tenant != TENANT) else { return Ok(None) };
        app.db.read(&Actor::public("billing"), |tx| {
            let Some(account) = account(tx, tenant)? else { return Ok(None) };
            Ok(Some(Self { account, best: term::best(tx, tenant)? }))
        })
    }

    /// What someone who can do something about the plan should know in time.
    fn news(&self, viewer: &Viewer) -> Option<News> {
        let term = self.best.as_ref()?;
        let day = time::date(term.until().local_date());
        let soon = term.until() - At::now() <= NOTICE;
        let admin = viewer.roles.iter().any(|role| role == "workspace_admin");
        let (text, action) = match (term.basis, term.state) {
            (_, State::Late) if self.account.owner == viewer.principal => {
                let text = format!(
                    "El último pago no pasó. Arréglalo antes del {day} para que puedan seguir guardando trabajo."
                );
                (text, "Arreglar el pago")
            }
            (Basis::Trial, _) if soon && admin => {
                (format!("La prueba termina el {day}."), "Ver los planes")
            }
            (Basis::Invoice, _) if soon && admin => {
                (format!("El plan termina el {day}."), "Ver los planes")
            }
            _ => return None,
        };
        Some(News { text, href: "/suscripcion", action })
    }
}

impl Billing {
    pub fn new(cfg: Polar, db: Db) -> Result<Self> {
        Ok(Self(Arc::new(Inner {
            cfg,
            db,
            partner: Partner::new(Duration::from_secs(5))?,
            patient: Partner::new(Duration::from_secs(40))?,
            memory: Mutex::default(),
            sales: tokio::sync::Mutex::new(None),
        })))
    }

    pub(crate) fn cfg(&self) -> &Polar {
        &self.0.cfg
    }

    /// Adds to whoever calls what the pages say about the plan of their workspace: whether nothing
    /// can be saved, and what they should know in time. It answers with what is already kept and
    /// asks Polar behind the request, so reading never waits for a payment service.
    pub(crate) fn look(app: &App, viewer: Viewer) -> Viewer {
        let Ok(Some(payer)) = Payer::find(app, viewer.tenant.as_deref()) else { return viewer };
        let billing = app.find::<Self>();
        let asked = billing.map(|billing| billing.known(&payer.account.external).is_some());
        // Before the first answer nobody can say that a workspace stopped paying.
        let suspended = payer.best.is_none() && asked.unwrap_or(true);
        let news = if viewer.via == Via::Session { payer.news(&viewer) } else { None };
        Viewer { suspended, news, ..viewer }
    }

    /// Whether a workspace has what Traza needs to go on working by itself for it.
    pub(crate) fn works(app: &App, tenant: &str) -> bool {
        match Payer::find(app, Some(tenant)) {
            Ok(payer) => payer.is_none_or(|payer| payer.best.is_some()),
            Err(_) => false,
        }
    }

    /// What is already known of a workspace. It asks Polar again behind the request when that
    /// is old.
    fn known(&self, external: &str) -> Option<Known> {
        let known = self.0.memory.lock().known.get(external).cloned();
        if known.as_ref().is_none_or(|known| known.until <= Instant::now()) {
            self.ask_behind(external.to_owned());
        }
        known
    }

    fn ask_behind(&self, external: String) {
        let mut memory = self.0.memory.lock();
        if memory.asking.contains(&external) {
            return;
        }
        memory.asking.push(external.clone());
        drop(memory);
        let billing = self.clone();
        tokio::spawn(async move {
            // A failure is already in the log, and the next request asks again.
            let _ = billing.said(&external, false).await;
            billing.0.memory.lock().asking.retain(|one| *one != external);
        });
    }

    /// Whether the subscription of a workspace would go on charging if nobody could enter it.
    pub(crate) async fn renews(app: &App, tenant: &str, now: bool) -> Result<bool> {
        let Some(billing) = app.find::<Self>() else { return Ok(false) };
        let sql = "SELECT external_id FROM billing_workspace WHERE tenant_id = ?";
        let found =
            app.db.read(&Actor::system("billing"), |tx| tx.value::<String>(sql, [tenant]))?;
        let Some(external) = found else { return Ok(false) };
        let said = billing.said(&external, now).await.map_err(|_| unavailable())?;
        Ok(said.pending && said.card.is_none_or(|card| !card.canceling))
    }

    /// Whether a customer of Polar is one of our workspaces.
    fn owns(&self, external: &str) -> bool {
        let sql = "SELECT 1 FROM billing_workspace WHERE external_id = ?";
        let found = self.0.db.read(&Actor::public("billing"), |tx| tx.exists(sql, [external]));
        found.unwrap_or(false)
    }

    /// Refuses a change when the workspace has no plan. Days of trial and periods paid with an
    /// invoice do not need to ask Polar.
    pub(crate) fn admits(app: &App, viewer: &Viewer, path: &str) -> Result<()> {
        if free(path) {
            return Ok(());
        }
        let Some(payer) = Payer::find(app, viewer.tenant.as_deref())? else { return Ok(()) };
        if payer.best.as_ref().is_some_and(|term| term.basis != Basis::Card) {
            return Ok(());
        }
        let billing = app.find::<Self>().ok_or_else(required)?;
        let asked = tokio::task::block_in_place(|| {
            let asking = billing.said(&payer.account.external, false);
            tokio::runtime::Handle::current().block_on(asking)
        });
        let access = match asked {
            Ok(_) => Payer::find(app, Some(&payer.account.tenant))?
                .is_some_and(|payer| payer.best.is_some()),
            // An outage of the payment service does not stop the work of someone who paid.
            Err(_) if payer.best.is_some() => true,
            Err(error) => return Err(error),
        };
        if access { Ok(()) } else { Err(required()) }
    }

    /// What Polar says of a workspace. The answer is reused for up to a minute while it gives
    /// access, and for a few seconds while someone may be paying.
    pub(crate) async fn said(&self, external: &str, now: bool) -> Result<Said> {
        let known = self.0.memory.lock().known.get(external).cloned();
        if let Some(known) = known.filter(|known| !now && known.until > Instant::now()) {
            return Ok(known.said);
        }
        // A notice may come while Polar answers. The second answer already includes it.
        for _ in 0..2 {
            let epoch = self.0.memory.lock().epoch;
            let (said, seconds) = self.subscriptions(external).await?;
            if self.0.memory.lock().epoch != epoch {
                continue;
            }
            self.remember(external, &said)?;
            let mut memory = self.0.memory.lock();
            if memory.known.len() > 4096 {
                memory.known.clear();
            }
            let until = Instant::now() + Duration::from_secs(seconds);
            let known = Known { said: said.clone(), until };
            memory.known.insert(external.to_owned(), known);
            return Ok(said);
        }
        Err(unavailable())
    }

    /// Keeps with the workspace what Polar said of its subscription, when it is news.
    fn remember(&self, external: &str, said: &Said) -> Result<()> {
        let system = Actor::system("billing");
        let sql = "SELECT tenant_id FROM billing_workspace WHERE external_id = ?";
        let kept = self.0.db.read(&system, |tx| {
            let Some(tenant) = tx.value::<String>(sql, [external])? else { return Ok(None) };
            let all = term::all(tx, &tenant)?;
            Ok(Some((tenant, all.into_iter().find(|term| term.basis == Basis::Card))))
        })?;
        let Some((tenant, earlier)) = kept else { return Ok(()) };
        let Some(card) = &said.card else {
            if earlier.is_some_and(|term| term.state != State::Ended) {
                self.0.db.write(&system, |tx| term::close(tx, &tenant, Basis::Card))?;
            }
            return Ok(());
        };
        let term = card.term(earlier.as_ref());
        if earlier.is_some_and(|earlier| !changed(&earlier, &term)) {
            return Ok(());
        }
        self.0.db.write(&system, |tx| {
            term::keep(tx, &tenant, &term)?;
            // Whoever pays has what they paid for, and no longer what they were trying.
            if term.alive(tx.now()) { term::close(tx, &tenant, Basis::Trial) } else { Ok(()) }
        })
    }

    /// Where a workspace stands. With `now` it asks Polar even if it has just answered.
    pub(crate) async fn standing(&self, account: &Account, now: bool) -> Result<Standing> {
        let said = self.said(&account.external, now).await;
        let best =
            self.0.db.read(&Actor::public("billing"), |tx| term::best(tx, &account.tenant))?;
        let said = match said {
            Ok(said) => said,
            // Days of trial and invoices do not depend on Polar.
            Err(_) if best.as_ref().is_some_and(|term| term.basis != Basis::Card) => {
                Said::default()
            }
            Err(error) => return Err(error),
        };
        Ok(Standing { term: best, portal: said.portal, pending: said.pending })
    }
}

/// Asks Polar about the subscriptions whose period ended or whose payment failed, and about the
/// workspaces from before Traza kept their plan. Nobody needs to come in for it.
pub(crate) async fn renew(app: Shared) -> Result<()> {
    let Some(billing) = app.find::<Billing>() else { return Ok(()) };
    let due: Vec<String> = app.db.read(&Actor::system("subscriptions"), |tx| {
        tx.values(
            "SELECT b.external_id FROM billing_workspace b
             LEFT JOIN billing_term t ON t.tenant_id = b.tenant_id AND t.basis = 'card'
             WHERE t.state = 'late' OR (t.state = 'active' AND t.ends_at <= ?)
                OR NOT EXISTS (SELECT 1 FROM billing_term o WHERE o.tenant_id = b.tenant_id)",
            [tx.now()],
        )
    })?;
    for external in due {
        // What fails is already in the log, and it is asked again the next time.
        let _ = billing.said(&external, true).await;
    }
    Ok(())
}

/// Whether a term says something that was not kept yet.
fn changed(earlier: &Term, now: &Term) -> bool {
    let facts = |term: &Term| {
        let (tier, every, state) = (term.tier.id(), term.every, term.state);
        (tier, every, state, term.ends, term.late, term.canceling, term.next.clone())
    };
    facts(earlier) != facts(now)
}
