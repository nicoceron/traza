//! One reading of a watch: claimed, asked outside any transaction and saved together with the
//! change it found.

use chrono::TimeDelta;
use traza_cases::{Cases, work::Revision};
use traza_db::{Actor, Lease, Tx};
use traza_kit::{Error, Result, canonical, digest};
use traza_market::lists::compared;
use traza_source::usage::{self, Ending, Outcome, Refusal, Unit, Workflow};
use traza_web::{Caller, Shared};

use super::{Row, Watch, row, suitable};
use crate::{
    change, lease,
    refresh::{self, Asked, Found, Observation, Save},
    store::{self, WRITE},
};

/// Longest wait before trying again a watch that found no units left.
const TOMORROW: i64 = 24;

/// A reading that began.
pub struct Claimed {
    pub watch: String,
    pub work: Revision,
    lease: Lease,
    run: String,
}

impl Claimed {
    fn unit(&self, revision: i64) -> Unit<'_> {
        Unit {
            workflow: Workflow::Watch,
            logical_key: &self.run,
            resource_id: &self.watch,
            case_id: &self.work.case_id,
            case_revision: Some(revision),
        }
    }
}

pub enum Claim {
    Run(Box<Claimed>),
    /// It is paused, it is not time yet or somebody else is reading it.
    Nothing,
    Refused(Refusal),
}

/// Takes the turn of a watch that is due.
pub fn claim(tx: &Tx, cases: &Cases, id: &str) -> Result<Claim> {
    store::scope(tx, WRITE)?;
    let Row { mut watch, lease, run, .. } = row(tx, id)?;
    let now = tx.now();
    let busy = lease.is_some_and(|lease| lease.live(now));
    if !watch.content.enabled || watch.next_due > now || busy {
        return Ok(Claim::Nothing);
    }
    let work = suitable(tx, cases, &watch.content)?;
    Asked::of(&work)?.allowed(tx)?;
    let run = run.unwrap_or_else(|| {
        format!("watch:{id}:{}", digest(&(watch.next_due.stamp(), watch.version)))
    });
    let claimed = Claimed { watch: id.to_owned(), lease: lease::new(tx), run, work };
    let unit = claimed.unit(claimed.work.revision);
    let who = compared(&claimed.work)?;
    if let Some(refusal) = lease::admit(tx, &unit, &who, &claimed.lease)? {
        watch.last_error = Some(refusal.code.clone());
        watch.next_due = now + TimeDelta::hours(watch.content.interval_hours.min(TOMORROW));
        close(tx, watch, None)?;
        return Ok(Claim::Refused(refusal));
    }
    watch.last_attempt = Some(now);
    watch.version += 1;
    tx.run(
        "UPDATE repeat_watch SET version = ?, payload_json = ?, lease_token = ?, lease_until = ?,
            operation_key = ?, claim_revision = ? WHERE tenant_id = ? AND watch_id = ?",
        (
            watch.version,
            canonical(&watch.at(now)),
            &claimed.lease.token,
            claimed.lease.until,
            &claimed.run,
            claimed.work.revision,
            tx.tenant()?,
            id,
        ),
    )?;
    Ok(Claim::Run(Box::new(claimed)))
}

/// Saves the end of a reading: the watch, and what the next one will be compared with when this
/// one read something.
fn close(tx: &Tx, mut watch: Watch, observation: Option<&Observation>) -> Result<Watch> {
    watch.version += 1;
    let watch = watch.at(tx.now());
    tx.run(
        "UPDATE repeat_watch SET version = ?, payload_json = ?, next_due = ?,
            observation_json = COALESCE(?, observation_json), lease_token = NULL,
            lease_until = NULL, operation_key = NULL, claim_revision = NULL
         WHERE tenant_id = ? AND watch_id = ?",
        (
            watch.version,
            canonical(&watch),
            watch.next_due,
            observation.map(canonical),
            &watch.tenant_id,
            &watch.watch_id,
        ),
    )?;
    let event = store::event("watch_run_completed", &watch.watch_id)
        .meta("case_id", &watch.content.case_id)
        .meta("error_code", &watch.last_error);
    tx.audit(event)?;
    Ok(watch)
}

/// Saves what a reading found in its case, tells what changed since the last complete one and
/// closes the turn. All of it or nothing.
pub fn finish(tx: &Tx, cases: &Cases, claimed: &Claimed, found: &Result<Found>) -> Result<Watch> {
    store::scope(tx, WRITE)?;
    let Row { mut watch, lease, observation: before, .. } = row(tx, &claimed.watch)?;
    lease::holds(&claimed.lease, lease.as_ref(), tx.now())?;
    watch.next_due = tx.now() + TimeDelta::hours(watch.content.interval_hours);
    let found = match found {
        Ok(found) => found,
        Err(error) => {
            let code = lease::failure(error);
            let ending = Ending {
                outcome: Outcome::Failed,
                source_calls: None,
                sources: Vec::new(),
                error_code: Some(&code),
            };
            usage::record(tx, &claimed.unit(claimed.work.revision), &ending)?;
            watch.last_error = Some(code);
            return close(tx, watch, None);
        }
    };
    let work = suitable(tx, cases, &watch.content)?;
    refresh::same_question(&claimed.work, &work)?;
    let after = refresh::keep(tx, cases, &work, found, &claimed.run, Save::News)?;
    usage::record(tx, &claimed.unit(after.case_revision), &after.ending())?;
    if let Some(before) = &before {
        change::detect(tx, &watch, before, &after)?;
    }
    told(&mut watch, &after);
    close(tx, watch, Some(&after.over(before)))
}

/// Notes in a watch how a reading ended.
fn told(watch: &mut Watch, seen: &Observation) {
    let whole = seen.whole();
    watch.last_error = (!whole).then(|| "SOURCE_INCOMPLETE".to_owned());
    if whole {
        watch.last_success = Some(seen.observed_at);
        let read = seen.collections.iter();
        watch.source_revisions =
            read.map(|item| (item.source_identity.clone(), item.revision.clone())).collect();
    }
}

/// Lets the watches of a case that have not read anything yet start from what a batch has just
/// read, instead of asking the same again.
pub fn learn(tx: &Tx, seen: &Observation) -> Result<()> {
    let new: Vec<String> = tx.values(
        "SELECT watch_id FROM repeat_watch WHERE tenant_id = ? AND enabled = 1
           AND observation_json IS NULL AND lease_token IS NULL
           AND payload_json ->> '$.case_id' = ? AND payload_json ->> '$.policy_version' = ?",
        (tx.tenant()?, &seen.case_id, &seen.policy_version),
    )?;
    for id in new {
        let Row { mut watch, .. } = row(tx, &id)?;
        watch.last_attempt = Some(tx.now());
        watch.next_due = tx.now() + TimeDelta::hours(watch.content.interval_hours);
        told(&mut watch, seen);
        close(tx, watch, Some(seen))?;
    }
    Ok(())
}

/// Reads a watch that is due, as the person who asks or the one who answers for it.
pub async fn go(app: &Shared, actor: &Actor, id: &str) -> Result<Option<Refusal>> {
    match app.db.write(actor, |tx| claim(tx, app.get::<Cases>(), id))? {
        Claim::Run(claimed) => carry(app, actor, &claimed).await.map(|()| None),
        Claim::Nothing => Ok(None),
        Claim::Refused(refusal) => Ok(Some(refusal)),
    }
}

/// Reads a watch right away without making anybody wait for the lists. Its page tells how the
/// reading goes.
pub fn now(caller: &Caller, id: &str) -> Result<()> {
    let cases = caller.get::<Cases>();
    let claimed = caller.write(|tx| {
        super::hurry(tx, cases, id)?;
        claim(tx, cases, id)
    })?;
    if let Claim::Run(claimed) = claimed {
        let (app, actor) = (caller.app.clone(), caller.actor.clone());
        tokio::spawn(async move {
            // What failed is already written in the watch.
            let _ = carry(&app, &actor, &claimed).await;
        });
    }
    Ok(())
}

/// Asks the lists of a reading that began and saves what they said, or why they did not.
async fn carry(app: &Shared, actor: &Actor, claimed: &Claimed) -> Result<()> {
    let cases = app.get::<Cases>();
    let found = refresh::ask(app, &claimed.work).await;
    if let Err(error) = &found {
        tracing::warn!(watch = claimed.watch, code = error.code(), "watch not read");
    }
    match app.db.write(actor, |tx| finish(tx, cases, claimed, &found)) {
        Ok(_) => Ok(()),
        // Somebody changed the case or the watch meanwhile. The next turn reads it as it is now.
        Err(error) if overtaken(&error) => app.db.write(actor, |tx| let_go(tx, claimed)),
        Err(error) => {
            app.db.write(actor, |tx| finish(tx, cases, claimed, &Err(error.clone())))?;
            Err(error)
        }
    }
}

fn overtaken(error: &Error) -> bool {
    ["CASE_REVISION_CHANGED", "REPEAT_LEASE_CONFLICT", "REPEAT_LEASE_EXPIRED"]
        .iter()
        .any(|code| error.is(code))
}

/// Gives the turn back when it is still this one's.
fn let_go(tx: &Tx, claimed: &Claimed) -> Result<()> {
    let freed = tx.run(
        "UPDATE repeat_watch SET lease_token = NULL, lease_until = NULL, operation_key = NULL,
            claim_revision = NULL WHERE tenant_id = ? AND watch_id = ? AND lease_token = ?",
        (tx.tenant()?, &claimed.watch, &claimed.lease.token),
    )?;
    if freed == 1 {
        usage::release(tx, &claimed.run, Outcome::Cancelled)?;
    }
    Ok(())
}

/// Notes that a watch could not even begin, and when to try again.
pub fn stuck(tx: &Tx, id: &str, code: &str) -> Result<()> {
    let Row { mut watch, .. } = row(tx, id)?;
    watch.last_error = Some(code.to_owned());
    watch.next_due = tx.now() + TimeDelta::hours(watch.content.interval_hours);
    close(tx, watch, None).map(|_| ())
}

/// Reads a watch now if it is due, and answers how it stands. Leaving does not stop a reading
/// that began.
pub async fn execute(caller: &Caller, id: &str) -> Result<Watch> {
    let (app, actor, watch) = (caller.app.clone(), caller.actor.clone(), id.to_owned());
    let refusal = tokio::spawn(async move { go(&app, &actor, &watch).await })
        .await
        .map_err(Error::internal)??;
    match refusal {
        Some(refusal) => Err(lease::refused(&refusal)),
        None => caller.read(|tx| super::get(tx, id)),
    }
}
