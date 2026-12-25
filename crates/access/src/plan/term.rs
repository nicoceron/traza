//! Which plan a workspace has and until when: the days it tries Traza, a subscription that the
//! payment service renews, or a period that the operator turned on after an invoice.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use traza_db::{Event, Pepper, Row, Tx, rusqlite};
use traza_kit::{At, Error, Result, canonical, choice};

use super::{Every, Plan, plans};
use crate::members::Identity;

/// Days to fix a payment that failed before nothing else can be saved.
pub(crate) const PATIENCE: TimeDelta = TimeDelta::days(7);
/// The payment service takes a while to renew. Nobody loses their work because of it.
const RENEWAL: TimeDelta = TimeDelta::days(1);
/// How whoever subscribed before there were plans is written down.
const BEFORE: &str = "before";

choice! {
    /// How a workspace got its plan.
    pub enum Basis {
        Trial = "trial" => "Prueba",
        Card = "card" => "Suscripción",
        Invoice = "invoice" => "Factura",
    }
}

choice! {
    pub enum State {
        Active = "active" => "Activa",
        Late = "late" => "Pago pendiente",
        Ended = "ended" => "Terminó",
    }
}

/// What a workspace has while a term lasts.
#[derive(Debug, Clone, Copy)]
pub enum Tier {
    Plan(&'static Plan),
    /// The subscription of someone who paid before there were plans: the largest one, without
    /// limits and at the price of that day.
    Before,
}

impl Tier {
    pub fn plan(self) -> &'static Plan {
        match self {
            Self::Plan(plan) => plan,
            Self::Before => plans().before().0,
        }
    }

    /// Price in dollars.
    pub fn usd(self, every: Every) -> i64 {
        match self {
            Self::Plan(plan) => plan.usd(every),
            Self::Before => plans().before().1,
        }
    }

    pub fn id(self) -> &'static str {
        match self {
            Self::Plan(plan) => &plan.id,
            Self::Before => BEFORE,
        }
    }

    pub fn parse(id: &str) -> Option<Self> {
        if id == BEFORE { Some(Self::Before) } else { plans().find(id).map(Self::Plan) }
    }

    /// The larger plan wins, and between equals the one without limits.
    fn rank(self) -> (usize, bool) {
        (plans().rank(self.plan()), matches!(self, Self::Before))
    }
}

/// A change of plan that waits for the next period.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Next {
    pub plan: String,
    pub every: Every,
    pub at: At,
}

#[derive(Debug, Clone)]
pub struct Term {
    pub basis: Basis,
    pub tier: Tier,
    pub every: Option<Every>,
    pub state: State,
    pub starts: At,
    pub ends: At,
    /// First time that a payment was seen failing.
    pub late: Option<At>,
    /// It ends with this period instead of renewing.
    pub canceling: bool,
    pub next: Option<Next>,
    /// What the operator wrote about it.
    pub note: Option<String>,
}

impl Term {
    /// Last moment in which it lets the workspace save something, if nothing else happens.
    pub fn until(&self) -> At {
        match (self.basis, self.state, self.late) {
            (Basis::Card, State::Late, Some(late)) => late + PATIENCE,
            (Basis::Card, State::Active, _) if !self.canceling => self.ends + RENEWAL,
            _ => self.ends,
        }
    }

    pub fn alive(&self, now: At) -> bool {
        self.state != State::Ended && self.until() > now
    }

    fn read(row: &Row<'_>) -> rusqlite::Result<Option<Self>> {
        // A plan that this version no longer sells gives nothing, instead of stopping the page.
        let Some(tier) = Tier::parse(&row.get::<_, String>(1)?) else { return Ok(None) };
        Ok(Some(Self {
            basis: row.get(0)?,
            tier,
            every: row.get(2)?,
            state: row.get(3)?,
            starts: row.get(4)?,
            ends: row.get(5)?,
            late: row.get(6)?,
            canceling: row.get(7)?,
            next: row
                .get::<_, Option<String>>(8)?
                .and_then(|text| serde_json::from_str(&text).ok()),
            note: row.get(9)?,
        }))
    }
}

/// Every term of a workspace, alive or not.
pub(crate) fn all(tx: &Tx, tenant: &str) -> Result<Vec<Term>> {
    let rows = tx.all(
        "SELECT basis, plan, every, state, starts_at, ends_at, late_at, canceling, next_json, note
         FROM billing_term WHERE tenant_id = ?",
        [tenant],
        Term::read,
    )?;
    Ok(rows.into_iter().flatten().collect())
}

/// The term that counts today: the largest plan, and between equals the one that lasts longest.
pub(crate) fn best(tx: &Tx, tenant: &str) -> Result<Option<Term>> {
    let alive = all(tx, tenant)?.into_iter().filter(|term| term.alive(tx.now()));
    Ok(alive.max_by_key(|term| (term.tier.rank(), term.until())))
}

/// The one that ended last, to say what somebody had.
pub(crate) fn last(tx: &Tx, tenant: &str) -> Result<Option<Term>> {
    Ok(all(tx, tenant)?.into_iter().max_by_key(|term| term.until()))
}

/// Saves a term in the place of the one with the same basis, and tells it in the history.
pub(crate) fn keep(tx: &Tx, tenant: &str, term: &Term) -> Result<()> {
    let next = term.next.as_ref().map(canonical);
    tx.run(
        "INSERT INTO billing_term VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12)
         ON CONFLICT(tenant_id, basis) DO UPDATE SET plan = ?3, every = ?4, state = ?5,
           starts_at = ?6, ends_at = ?7, late_at = ?8, canceling = ?9, next_json = ?10,
           note = ?11, updated_at = ?12",
        (
            tenant,
            term.basis,
            term.tier.id(),
            term.every,
            term.state,
            term.starts,
            term.ends,
            term.late,
            term.canceling,
            next,
            &term.note,
            tx.now(),
        ),
    )?;
    let event = Event::new("plan_changed", "billing:read", "billing_term", tenant)
        .reason("workspace_plan")
        .meta("basis", term.basis)
        .meta("plan", term.tier.id())
        .meta("state", term.state)
        .meta("ends_at", term.ends);
    tx.as_system(tenant)?.audit(event)?;
    Ok(())
}

/// Ends a term today.
pub(crate) fn close(tx: &Tx, tenant: &str, basis: Basis) -> Result<()> {
    let term = all(tx, tenant)?.into_iter().find(|term| term.basis == basis);
    let Some(mut term) = term.filter(|term| term.state != State::Ended) else { return Ok(()) };
    term.state = State::Ended;
    term.ends = term.ends.min(tx.now());
    (term.late, term.next) = (None, None);
    keep(tx, tenant, &term)
}

/// What recognizes whoever tried the service: the account they came with and their mailbox.
fn marks(pepper: &Pepper, identity: &Identity) -> [String; 2] {
    [
        pepper.mark(&format!("trial:{}|{}", identity.issuer, identity.subject)),
        pepper.mark(&format!("trial:{}", mailbox(&identity.email))),
    ]
}

/// Whether someone can still try the service.
pub(crate) fn untried(tx: &Tx, pepper: &Pepper, identity: &Identity) -> Result<bool> {
    let sql = "SELECT 1 FROM billing_tried WHERE mark IN (?, ?)";
    Ok(!tx.exists(sql, marks(pepper, identity))?)
}

/// The mailbox behind an address. What follows a plus sign, and the dots of a Gmail address, only
/// give the same mailbox more names.
fn mailbox(email: &str) -> String {
    let (name, domain) = email.split_once('@').unwrap_or((email, ""));
    let name = name.split('+').next().unwrap_or(name);
    match domain {
        "gmail.com" | "googlemail.com" => format!("{}@gmail.com", name.replace('.', "")),
        _ => format!("{name}@{domain}"),
    }
}

pub(crate) fn used() -> Error {
    Error::conflict("TRIAL_USED", "Ya probaste Traza con esta cuenta. Elige un plan para seguir.")
}

/// Starts the days in which a workspace tries Traza without paying.
pub(crate) fn begin_trial(
    tx: &Tx,
    pepper: &Pepper,
    tenant: &str,
    identity: &Identity,
) -> Result<()> {
    if !untried(tx, pepper, identity)? {
        return Err(used());
    }
    for mark in marks(pepper, identity) {
        let sql = "INSERT INTO billing_tried (mark, started_at) VALUES (?, ?)";
        tx.run(sql, (mark, tx.now()))?;
    }
    let (plan, days) = plans().trial();
    let term = Term {
        basis: Basis::Trial,
        tier: Tier::Plan(plan),
        every: None,
        state: State::Active,
        starts: tx.now(),
        ends: tx.now() + TimeDelta::days(days),
        late: None,
        canceling: false,
        next: None,
        note: None,
    };
    keep(tx, tenant, &term)
}
