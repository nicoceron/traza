//! Long work that goes on after the request that asked for it.

use std::{
    collections::HashSet,
    sync::{Arc, Mutex, MutexGuard, PoisonError},
};

use traza_kit::Result;

use crate::App;

type Name = (&'static str, String);

/// What this program is doing now, so that it never does the same thing twice.
#[derive(Default)]
pub(crate) struct Going(Mutex<HashSet<Name>>);

impl Going {
    fn names(&self) -> MutexGuard<'_, HashSet<Name>> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// Holds the place of some work until it ends, whichever way it ends.
struct Turn {
    app: Arc<App>,
    name: Name,
}

impl Drop for Turn {
    fn drop(&mut self) {
        self.app.going.names().remove(&self.name);
    }
}

impl App {
    /// Starts some work, unless it is going on already or there are `most` of its kind. Says
    /// whether it started.
    pub fn start(
        self: &Arc<Self>,
        kind: &'static str,
        id: &str,
        most: usize,
        work: impl Future<Output = Result<()>> + Send + 'static,
    ) -> bool {
        let name = (kind, id.to_owned());
        {
            let mut names = self.going.names();
            let full = names.iter().filter(|(other, _)| *other == kind).count() >= most;
            if full || !names.insert(name.clone()) {
                return false;
            }
        }
        let turn = Turn { app: self.clone(), name };
        tokio::spawn(async move {
            if let Err(error) = work.await {
                tracing::warn!(kind, id = turn.name.1, code = error.code(), "work stopped");
            }
        });
        true
    }

    pub fn is_going(&self, kind: &'static str, id: &str) -> bool {
        self.going.names().contains(&(kind, id.to_owned()))
    }
}
