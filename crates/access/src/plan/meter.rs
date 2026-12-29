//! How much of its plan a workspace has used, and whether more of something fits in it.

use serde::Serialize;
use traza_db::{Actor, Tx};
use traza_kit::{Error, Month, Result, fmt, time};
use traza_web::{App, MCP, Req, Viewer};

use super::{
    Measure, Plan, Product,
    parts::{assistant, without},
    plans, term,
};
use crate::{billing, local::TENANT};

/// What a workspace may use today.
#[derive(Debug, Clone, Copy)]
pub enum Allowance {
    /// Nobody measures it: a computer of its own, or a workspace that the operator pays for.
    Open,
    /// It paid before there were plans, so it keeps everything without limits.
    Before,
    Plan(&'static Plan),
    /// Its plan ended. Everything saved can still be read.
    Reading,
    /// Nobody came in, so there is no workspace. The open pages show what is free.
    Visitor,
}

impl Allowance {
    /// How much of something fits, or `None` without a limit.
    pub fn most(self, what: Measure) -> Option<i64> {
        match self {
            Self::Open | Self::Before => None,
            Self::Plan(plan) => Some(plan.most(what)),
            Self::Reading if what == Measure::Watched => Some(plans().free.watched),
            Self::Reading | Self::Visitor => Some(0),
        }
    }

    pub fn includes(self, product: Product) -> bool {
        match self {
            Self::Open => true,
            Self::Before => plans().before().0.includes(product),
            Self::Plan(plan) => plan.includes(product),
            Self::Reading | Self::Visitor => false,
        }
    }

    /// Whether signed notices can go to other programs.
    pub fn notices(self) -> bool {
        self.has(|plan| plan.notices)
    }

    /// Whether an assistant of their own can be connected.
    pub fn assistant(self) -> bool {
        self.has(|plan| plan.assistant)
    }

    fn has(self, part: impl Fn(&Plan) -> bool) -> bool {
        match self {
            Self::Open | Self::Before => true,
            Self::Plan(plan) => part(plan),
            Self::Reading | Self::Visitor => false,
        }
    }
}

/// How much of something was used, out of how much.
#[derive(Debug, Clone, Copy, Serialize)]
pub struct Use {
    pub what: Measure,
    pub used: i64,
    pub most: Option<i64>,
}

impl Use {
    pub fn left(&self) -> Option<i64> {
        self.most.map(|most| (most - self.used).max(0))
    }

    /// Percentage used, up to 100.
    pub fn share(&self) -> f64 {
        match self.most {
            None => 0.0,
            Some(0) => 100.0,
            Some(most) => (self.used as f64 / most as f64 * 100.0).min(100.0),
        }
    }
}

/// What the workspace of this transaction may use.
pub fn allowance(tx: &Tx) -> Result<Allowance> {
    if tx.principal().is_err() {
        return Ok(Allowance::Visitor);
    }
    of(tx, tx.tenant()?)
}

/// How many rows of each public list the person behind this request may see and take with them.
/// `None` when they may have all of them, which takes a plan.
pub fn rows() -> Option<usize> {
    let req = Req::current()?;
    let free = |tx: &Tx| Ok(matches!(allowance(tx)?, Allowance::Reading | Allowance::Visitor));
    let free = req.app.db.read(&req.actor(), free).unwrap_or(true);
    free.then(|| plans().free.rows as usize)
}

/// The same for any workspace.
pub(crate) fn of(tx: &Tx, tenant: &str) -> Result<Allowance> {
    if tenant == TENANT || !billing::charged(tx, tenant)? {
        return Ok(Allowance::Open);
    }
    Ok(match term::best(tx, tenant)?.map(|term| term.tier) {
        None => Allowance::Reading,
        Some(term::Tier::Before) => Allowance::Before,
        Some(term::Tier::Plan(plan)) => Allowance::Plan(plan),
    })
}

fn used(tx: &Tx, tenant: &str, what: Measure) -> Result<i64> {
    let month = Month::of(tx.now()).to_string();
    match what {
        Measure::People => people(tx, tenant),
        Measure::Watched => tx.count(
            "SELECT (SELECT COUNT(*) FROM repeat_watch WHERE tenant_id = ?1 AND enabled = 1)
                  + (SELECT COUNT(*) FROM follow_thing WHERE tenant_id = ?1)",
            [tenant],
        ),
        Measure::Checks => tx.count(
            "SELECT COUNT(*) FROM plan_company WHERE tenant_id = ? AND month = ?",
            (tenant, month),
        ),
        Measure::Files => tx.count(
            "SELECT COALESCE(SUM(r.payload_json ->> '$.object.size_bytes'), 0)
             FROM document_state s JOIN document_revision r ON r.tenant_id = s.tenant_id
               AND r.document_id = s.document_id AND r.revision = s.revision
             WHERE s.tenant_id = ? AND s.quarantine <> 'deleted'",
            [tenant],
        ),
        Measure::Rows | Measure::Calls | Measure::Questions => tx.count(
            "SELECT used FROM plan_usage WHERE tenant_id = ? AND month = ? AND measure = ?",
            (tenant, month, what),
        ),
    }
}

/// People who can enter, and those who were invited and still can come.
pub(crate) fn people(tx: &Tx, tenant: &str) -> Result<i64> {
    tx.count(
        "SELECT (SELECT COUNT(*) FROM identity_membership m
                 JOIN identity_principal p ON p.principal_id = m.principal_id AND p.active = 1
                 WHERE m.tenant_id = ?1)
              + (SELECT COUNT(*) FROM identity_invite i
                 WHERE i.tenant_id = ?1 AND i.accepted_at IS NULL AND i.revoked_at IS NULL
                   AND cpdi_utc_deadline(i.expires_at) > cpdi_utc_deadline(?2))",
        (tenant, tx.now()),
    )
}

/// Everything that the plan counts, as it stands.
pub fn uses(tx: &Tx) -> Result<Vec<Use>> {
    let (tenant, allowance) = (tx.tenant()?, allowance(tx)?);
    let one = |what: &Measure| {
        Ok(Use { what: *what, used: used(tx, tenant, *what)?, most: allowance.most(*what) })
    };
    Measure::ALL.iter().map(one).collect()
}

/// How much more of something fits, or `None` without a limit.
pub fn room(tx: &Tx, what: Measure) -> Result<Option<Use>> {
    let Some(most) = allowance(tx)?.most(what) else { return Ok(None) };
    Ok(Some(Use { what, used: used(tx, tx.tenant()?, what)?, most: Some(most) }))
}

/// Fails when `more` of something does not fit in the plan of the workspace.
pub fn admit(tx: &Tx, what: Measure, more: i64) -> Result<()> {
    admit_in(tx, tx.tenant()?, what, more)
}

pub(crate) fn admit_in(tx: &Tx, tenant: &str, what: Measure, more: i64) -> Result<()> {
    let allowance = of(tx, tenant)?;
    let Some(most) = allowance.most(what) else { return Ok(()) };
    let one = Use { what, used: used(tx, tenant, what)?, most: Some(most) };
    if one.used + more <= most { Ok(()) } else { Err(full(tx, allowance, &one, more)) }
}

/// Counts `more` of something that is measured by the month, when it fits.
pub fn spend(tx: &Tx, what: Measure, more: i64) -> Result<()> {
    let tenant = tx.tenant()?;
    admit_in(tx, tenant, what, more)?;
    if matches!(of(tx, tenant)?, Allowance::Open) {
        return Ok(());
    }
    tx.run(
        "INSERT INTO plan_usage VALUES (?1, ?2, ?3, ?4)
         ON CONFLICT(tenant_id, month, measure) DO UPDATE SET used = used + ?4",
        (tenant, Month::of(tx.now()).to_string(), what, more),
    )?;
    Ok(())
}

/// Counts the rows of public data in a file. Without a plan the small ones are free.
pub fn download(tx: &Tx, rows: usize) -> Result<()> {
    let (rows, free) = (rows as i64, plans().free.rows);
    if !matches!(allowance(tx)?, Allowance::Reading | Allowance::Visitor) {
        return spend(tx, Measure::Rows, rows);
    }
    if rows <= free {
        return Ok(());
    }
    let message = format!(
        "Sin un plan, cada descarga trae hasta {} filas y esta tiene {}. Filtra para bajar menos o elige un plan.",
        fmt::int(free),
        fmt::int(rows)
    );
    Err(Error::forbidden("PLAN_LIMIT_REACHED", message)
        .with("measure", Measure::Rows.as_str())
        .with("limit", free)
        .with("used", 0))
}

/// Counts a call of another program. Asking whose a key is never costs one, and neither does what
/// an assistant says before using a tool, which counts on its own.
pub(crate) fn count_call(app: &App, viewer: &Viewer, path: &str) -> Result<()> {
    let tenant = viewer.tenant.as_deref().filter(|_| !matches!(path, "/v1/me" | MCP));
    let Some(tenant) = tenant else { return Ok(()) };
    let system = Actor::system("calls").within(tenant);
    let connected = viewer.through.is_some();
    let open = app.db.read(&system, |tx| {
        if connected {
            assistant(tx)?;
        }
        Ok(matches!(allowance(tx)?, Allowance::Open))
    })?;
    if open { Ok(()) } else { app.db.write(&system, |tx| spend(tx, Measure::Calls, 1)) }
}

/// What a plan has of something, in words that follow "incluye".
pub(crate) fn amount(what: Measure, count: i64) -> String {
    match what {
        Measure::People => fmt::count(count, "persona", "personas"),
        Measure::Watched => fmt::count(count, "seguimiento", "seguimientos"),
        Measure::Checks => {
            fmt::count(count, "empresa comparada con listas", "empresas comparadas con listas")
        }
        Measure::Rows => fmt::count(count, "fila descargada", "filas descargadas"),
        Measure::Calls => {
            fmt::count(count, "respuesta a otros programas", "respuestas a otros programas")
        }
        Measure::Questions => fmt::count(count, "pregunta al asistente", "preguntas al asistente"),
        Measure::Files => format!("{} de documentos", fmt::bytes(count as u64)),
    }
}

/// Something that a plan does not have at all, or that ran out.
pub(crate) const fn thing(what: Measure) -> &'static str {
    match what {
        Measure::People => "personas",
        Measure::Watched => "seguimientos",
        Measure::Checks => "comparaciones con listas",
        Measure::Rows => "descargas",
        Measure::Calls => "respuestas a otros programas",
        Measure::Questions => "preguntas al asistente",
        Measure::Files => "documentos",
    }
}

/// What a workspace without room for another company can still do.
pub const AGAIN: &str = "Las que ya compararon este mes se pueden repetir.";

/// Why something does not fit, and what can be done about it.
pub(super) fn full(tx: &Tx, allowance: Allowance, one: &Use, more: i64) -> Error {
    let (what, most) = (one.what, one.most.unwrap_or_default());
    let message = match allowance {
        Allowance::Plan(plan) if most > 0 => over(tx, plan, one, most, more),
        _ => return without(allowance, thing(what), |plan| plan.most(what) > 0),
    };
    let known = Error::forbidden("PLAN_LIMIT_REACHED", message);
    known.with("measure", what.as_str()).with("limit", most).with("used", one.used)
}

fn over(tx: &Tx, plan: &Plan, one: &Use, most: i64, more: i64) -> String {
    let (name, includes) = (&plan.name, amount(one.what, most));
    let next = time::date(Month::of(tx.now()).ends().local_date());
    let left = one.left().unwrap_or_default();
    match one.what {
        Measure::People => {
            format!("El plan {name} es para {includes}. Cambia de plan para sumar a alguien más.")
        }
        Measure::Watched => {
            format!(
                "El plan {name} incluye {includes} y no queda espacio para otro. Deja alguno o cambia de plan."
            )
        }
        Measure::Files => {
            let used = fmt::bytes(one.used as u64);
            format!("No cabe. El plan {name} incluye {includes} y ya van {used}.")
        }
        Measure::Rows if left > 0 => {
            let remain = if left == 1 { "queda" } else { "quedan" };
            format!(
                "Son {} y al plan {name} le {remain} {} este mes. Filtra para bajar menos o cambia de plan.",
                fmt::count(more, "fila", "filas"),
                fmt::int(left)
            )
        }
        Measure::Checks => format!(
            "El plan {name} incluye {includes} al mes y no queda más. {AGAIN} Vuelve a empezar el {next}."
        ),
        _ => format!(
            "El plan {name} incluye {includes} al mes y no queda más. Vuelve a empezar el {next}."
        ),
    }
}
