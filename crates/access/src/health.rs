//! Whether this installation can work, for whoever watches over it from outside.

use std::time::{Duration, Instant};

use serde::Serialize;
use serde_json::{Value, json};
use tokio::sync::Mutex;
use traza_kit::At;
use traza_web::Shared;

/// Reading the whole database takes a while, so an answer is good for this long.
const FRESH: Duration = Duration::from_secs(300);

#[derive(Debug, Clone, Serialize)]
struct Check {
    name: &'static str,
    status: &'static str,
    latency_ms: u64,
    safe_code: Option<&'static str>,
    checked_at: At,
}

/// Result of the last check, shared by everyone who asks.
#[derive(Default)]
pub struct Health(Mutex<Option<(Instant, Check)>>);

impl Health {
    async fn check(app: &Shared) -> Check {
        let mut kept = app.get::<Self>().0.lock().await;
        if let Some((_, check)) = kept.as_ref().filter(|(read, _)| read.elapsed() < FRESH) {
            return check.clone();
        }
        let started = Instant::now();
        let outcome = app.db.check();
        if let Err(error) = &outcome {
            tracing::error!(%error, "the database did not pass its check");
        }
        let check = Check {
            name: "application_state",
            status: if outcome.is_ok() { "ok" } else { "unavailable" },
            latency_ms: started.elapsed().as_millis() as u64,
            safe_code: outcome.is_err().then_some("STATE_INTEGRITY_FAILED"),
            checked_at: At::now(),
        };
        *kept = Some((started, check.clone()));
        check
    }

    /// The process answers. It does not touch the database, so a slow disk does not restart it.
    pub(crate) fn live(app: &Shared) -> Value {
        json!({"status": "ok", "release_id": app.cfg.release, "timestamp": At::now()})
    }

    pub(crate) async fn ready(app: &Shared) -> (bool, Value) {
        let check = Self::check(app).await;
        let ready = check.status == "ok";
        let body = json!({"ready": ready, "release_id": app.cfg.release,
            "degraded_features": [], "safe_codes": check.safe_code.into_iter().collect::<Vec<_>>()});
        (ready, body)
    }

    pub(crate) async fn startup(app: &Shared) -> (bool, Value) {
        let check = Self::check(app).await;
        let ready = check.status == "ok";
        let status = if ready { "ready" } else { "failed" };
        (ready, json!({"status": status, "release_id": app.cfg.release, "checks": [check]}))
    }
}
