//! What this slice adds to a case.

use traza_cases::{Hook, ui::Sheet, work::Revision};
use traza_db::Tx;
use traza_kit::Result;
use traza_web::Html;

use crate::{ui, webhook};

/// Tells other systems about each new version of a case, and says in it how its company is
/// watched.
pub struct Hooks;

impl Hook for Hooks {
    fn written(&self, tx: &Tx, work: &Revision) -> Result<()> {
        webhook::queue::revision(tx, work)
    }

    fn checks(&self, tx: &Tx, sheet: &Sheet) -> Result<Option<Html>> {
        ui::panel(tx, sheet)
    }
}
