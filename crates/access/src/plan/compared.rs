//! Companies that are compared with official lists. Each one counts once a month, however many
//! times it is compared.

use traza_db::Tx;
use traza_kit::{Month, Result, digest, nit, text};

use super::{
    Measure, Use,
    meter::{allowance, full, room},
};

/// Somebody that is compared, by the number or, without one, by the name. Only what tells it
/// from others is stored.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct Compared(String);

impl Compared {
    pub fn new(name: &str, number: Option<&str>) -> Self {
        Self(match number.and_then(nit::parse) {
            Some(number) => digest(&("number", number.base)),
            None => digest(&("name", text::fold(name))),
        })
    }
}

/// Counts a company for `run`, or says how much of the plan was used when it does not fit.
pub fn compare(tx: &Tx, who: &Compared, run: &str) -> Result<Option<Use>> {
    let Some(checks) = room(tx, Measure::Checks)? else { return Ok(None) };
    if counted(tx, who)? {
        return Ok(None);
    }
    if checks.left() == Some(0) {
        return Ok(Some(checks));
    }
    tx.run(
        "INSERT INTO plan_company VALUES (?, ?, ?, ?)",
        (tx.tenant()?, Month::of(tx.now()).to_string(), &who.0, run),
    )?;
    Ok(None)
}

/// Like [`compare`], for whoever waits for the answer.
pub fn admit_company(tx: &Tx, who: &Compared, run: &str) -> Result<()> {
    match compare(tx, who, run)? {
        None => Ok(()),
        Some(checks) => Err(full(tx, allowance(tx)?, &checks, 1)),
    }
}

/// Forgets what a run counted, because it could not compare anything.
pub fn give_back(tx: &Tx, run: &str) -> Result<()> {
    tx.run("DELETE FROM plan_company WHERE tenant_id = ? AND run = ?", (tx.tenant()?, run))?;
    Ok(())
}

/// How many of these companies the month does not count yet.
pub fn uncounted(tx: &Tx, companies: &[Compared]) -> Result<i64> {
    let mut new = 0;
    for who in companies {
        new += i64::from(!counted(tx, who)?);
    }
    Ok(new)
}

fn counted(tx: &Tx, who: &Compared) -> Result<bool> {
    tx.exists(
        "SELECT 1 FROM plan_company WHERE tenant_id = ? AND month = ? AND company = ?",
        (tx.tenant()?, Month::of(tx.now()).to_string(), &who.0),
    )
}
