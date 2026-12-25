//! Whoever does long work holds a lease, so that nobody does the same twice.

use std::sync::LazyLock;

use chrono::TimeDelta;
use traza_kit::At;

use crate::Tx;

/// Name of this program while it is open. Only one uses a workspace at a time, so a lease with
/// another name belongs to work that nobody will finish.
static HERE: LazyLock<String> = LazyLock::new(|| {
    let name: u64 = rand::random();
    format!("lease_{name:016x}")
});

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Lease {
    pub token: String,
    pub until: At,
}

impl Lease {
    /// `patience` is how long the work may take before somebody else takes its place.
    pub fn new(tx: &Tx, patience: TimeDelta) -> Self {
        Self { token: tx.id(&HERE), until: tx.now() + patience }
    }

    /// Whether the work that holds it may still finish.
    pub fn live(&self, now: At) -> bool {
        let ours = self.token.strip_prefix(HERE.as_str());
        self.until > now && ours.is_some_and(|rest| rest.starts_with('_'))
    }
}
