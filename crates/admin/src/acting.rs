//! Who asks and who answers, and in which workspace.

use traza_db::{Event, Tx};
use traza_kit::{Result, cursor_decode};

/// Someone who asks for help or answers inside a workspace.
///
/// People ask inside their own. Whoever runs the installation answers everybody, and in the
/// workspace of someone else the transaction works as Traza while each record keeps the name of
/// who really wrote it.
pub struct Acting<'t, 'c> {
    pub tx: &'t Tx<'c>,
    pub person: String,
    /// Whether this person reads and answers what others write.
    pub answers: bool,
}

impl<'t, 'c> Acting<'t, 'c> {
    /// The person of this transaction, in their own workspace.
    pub fn own(tx: &'t Tx<'c>) -> Result<Self> {
        tx.require("support:write")?;
        tx.tenant()?;
        Ok(Self { tx, person: tx.principal_id()?.into(), answers: tx.can("support:triage") })
    }

    /// Whose records this person sees. `None` means everybody's.
    pub fn only(&self) -> Option<&str> {
        (!self.answers).then_some(self.person.as_str())
    }

    /// Adds an event to the history of the workspace, naming whoever wrote from outside.
    pub fn audit(&self, event: Event) -> Result<()> {
        let outside = self.tx.principal_id()? != self.person;
        let event = if outside { event.meta("operator", &self.person) } else { event };
        self.tx.audit(event)?;
        Ok(())
    }
}

/// Does something in the workspace where a record lives. Only whoever answers everybody may
/// reach one that is not their own.
pub fn within<T>(tx: &Tx, tenant: &str, work: impl FnOnce(&Acting) -> Result<T>) -> Result<T> {
    let own = Acting::own(tx)?;
    if tx.tenant()? == tenant {
        return work(&own);
    }
    tx.require("support:triage")?;
    let there = tx.as_system(tenant)?;
    work(&Acting { tx: &there, ..own })
}

/// Where a list ordered by instant goes on.
#[derive(Default)]
pub struct Place {
    pub instant: Option<String>,
    pub id: Option<String>,
}

impl Place {
    /// The place that a cursor of this list names, or its beginning.
    pub fn after(cursor: Option<&str>, scope: &str) -> Result<Self> {
        let named = cursor_decode(cursor, scope)?.map(<[String; 2]>::try_from);
        let Some(Ok([instant, id])) = named else { return Ok(Self::default()) };
        Ok(Self { instant: Some(instant), id: Some(id) })
    }
}
