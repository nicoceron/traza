//! What this slice adds to a case.

use std::collections::BTreeSet;

use serde_json::Value;
use traza_cases::{
    Draft, Hook,
    policy::{Collection, PolicyContent},
    ui::Sheet,
    work::{Content, Evidence, Revision},
};
use traza_db::Tx;
use traza_kit::{Error, Result, error::explain};
use traza_web::Html;

use crate::lists::{
    self,
    in_cases::{self, UseState},
    model::ListStatus,
    store,
};

/// Comparisons with private lists: what they prove, when they stop holding and how they look.
pub struct Hooks;

impl Hook for Hooks {
    fn guard(&self, _: &Tx, _prior: Option<&Revision>, next: &Draft) -> Result<()> {
        in_cases::guard(next)
    }

    fn written(&self, tx: &Tx, work: &Revision) -> Result<()> {
        in_cases::remember(tx, work)
    }

    fn gaps(&self, tx: &Tx, content: &Content, evidence: &[Evidence]) -> Result<Vec<String>> {
        let stale: BTreeSet<_> = in_cases::uses(tx, content, evidence)?
            .into_iter()
            .filter(|used| used.required && used.state != UseState::Current)
            .map(|used| format!("PRIVATE_LIST_RECHECK_REQUIRED:{}", used.check_id))
            .collect();
        Ok(stale.into_iter().collect())
    }

    fn readiness(&self, tx: &Tx, work: &Revision) -> Result<Vec<Value>> {
        let uses = in_cases::uses(tx, &work.content, &work.evidence)?;
        uses.iter().map(|used| Ok(serde_json::to_value(used)?)).collect()
    }

    fn explain(&self, code: &str) -> Option<String> {
        let code = code.split(':').next().filter(|code| code.starts_with("PRIVATE_LIST_"))?;
        explain(code).map(str::to_owned)
    }

    fn show(&self, item: &Evidence) -> Option<Html> {
        lists::ui::show(item)
    }

    /// A policy can only ask for lists that are in use.
    fn policy(&self, tx: &Tx, content: &PolicyContent) -> Result<()> {
        let today = tx.now().date();
        for rule in content.checks.iter().filter(|rule| rule.collection == Collection::PrivateList)
        {
            let usable = store::card(tx, &rule.source_id, None)
                .is_ok_and(|card| card.status == ListStatus::Active && !card.expired(today));
            if !usable {
                return Err(Error::invalid(
                    "POLICY_PRIVATE_LIST_UNAVAILABLE",
                    "La política pide una lista propia que ya no está en uso. Elige otra o quita esa verificación.",
                )
                .with("check_id", rule.check_id.as_str()));
            }
        }
        Ok(())
    }

    fn sources(&self, tx: &Tx) -> Result<Vec<(String, String)>> {
        if !tx.can("private_list:read") {
            return Ok(Vec::new());
        }
        let today = tx.now().date();
        let mut lists = store::list(tx, "", 200)?.items;
        lists.retain(|card| card.status == ListStatus::Active && !card.expired(today));
        lists.sort_by_key(|card| traza_kit::text::fold(&card.metadata.name));
        let named = lists
            .iter()
            .map(|card| (card.list_id.to_string(), format!("Lista propia {}", card.metadata.name)));
        Ok(named.collect())
    }

    fn checks(&self, tx: &Tx, sheet: &Sheet) -> Result<Option<Html>> {
        lists::ui::panel(tx, sheet)
    }
}
