use std::{
    collections::{HashMap, VecDeque},
    time::{Duration, Instant},
};

use parking_lot::Mutex;
use traza_kit::Error;

const OVERFLOW: &str = "\0overflow";

/// Counts requests per visitor inside a moving window.
pub struct SlidingWindow {
    limit: usize,
    window: Duration,
    max_keys: usize,
    state: Mutex<State>,
}

struct State {
    events: HashMap<String, VecDeque<Instant>>,
    next_sweep: Instant,
}

impl SlidingWindow {
    pub fn per_minute(limit: usize) -> Self {
        Self::new(limit, Duration::from_secs(60))
    }

    pub fn new(limit: usize, window: Duration) -> Self {
        let state = State { events: HashMap::new(), next_sweep: Instant::now() + window };
        Self { limit, window, max_keys: 50_000, state: Mutex::new(state) }
    }

    /// Fails when `key` asked for too much, with what to tell it.
    pub fn check(&self, key: &str) -> traza_kit::Result<()> {
        self.admit(key).map_err(|wait| {
            let seconds = wait.as_secs().max(1);
            Error::rate_limited(
                "RATE_LIMITED",
                format!("Hiciste muchas solicitudes. Intenta de nuevo en {seconds} segundos."),
            )
            .with("retry_after_seconds", seconds)
        })
    }

    /// `Ok` when admitted. Otherwise the wait until a slot frees.
    pub fn admit(&self, key: &str) -> Result<(), Duration> {
        let now = Instant::now();
        let mut state = self.state.lock();
        if now >= state.next_sweep {
            state.next_sweep = now + self.window;
            let window = self.window;
            state.events.retain(|_, events| {
                events.back().is_some_and(|last| now.duration_since(*last) < window)
            });
        }
        let key = if state.events.contains_key(key) || state.events.len() < self.max_keys {
            key
        } else {
            OVERFLOW
        };
        let events = state.events.entry(key.to_owned()).or_default();
        while events.front().is_some_and(|first| now.duration_since(*first) >= self.window) {
            events.pop_front();
        }
        if events.len() >= self.limit {
            let first = events.front().copied().unwrap_or(now);
            return Err(self.window.saturating_sub(now.duration_since(first)));
        }
        events.push_back(now);
        Ok(())
    }
}
