//! Runs the repeated work of every slice inside the process.

use std::panic::AssertUnwindSafe;

use futures::FutureExt;
use tokio::{task::JoinSet, time::MissedTickBehavior};

use crate::Shared;

/// Starts every job. They stop when the returned set is dropped.
pub(crate) fn start(app: &Shared) -> JoinSet<()> {
    let mut running = JoinSet::new();
    if app.cfg.jobs {
        for index in 0..app.jobs().len() {
            running.spawn(repeat(app.clone(), index));
        }
    }
    running
}

/// One job never overlaps itself, and a failure only waits for the next turn.
async fn repeat(app: Shared, index: usize) {
    let job = &app.jobs()[index];
    let mut clock = tokio::time::interval(app.cfg.pace.unwrap_or(job.every));
    clock.set_missed_tick_behavior(MissedTickBehavior::Delay);
    loop {
        clock.tick().await;
        match AssertUnwindSafe((job.run)(app.clone())).catch_unwind().await {
            Ok(Ok(())) => {}
            Ok(Err(error)) => tracing::warn!(job = job.name, %error, "job failed"),
            Err(_) => tracing::error!(job = job.name, "job panicked"),
        }
    }
}
