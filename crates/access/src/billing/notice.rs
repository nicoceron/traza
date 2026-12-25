//! Notices that Polar sends when something changes. One grants nothing by itself: it only makes
//! Traza ask again.

use std::time::{Duration, Instant};

use base64::{Engine, engine::general_purpose::STANDARD};
use hmac::{Hmac, KeyInit, Mac};
use http::HeaderMap;
use serde_json::Value;
use sha2::Sha256;
use subtle::ConstantTimeEq;
use traza_kit::{At, Error, Result};

use super::{Billing, polar::API};

/// Seconds between the clock of a notice and this one.
const TOLERANCE: i64 = 300;

impl Billing {
    /// Checks a notice and forgets what was known, so the next question goes to Polar. A notice
    /// that already came does nothing.
    pub(crate) fn notice(&self, headers: &HeaderMap, body: &[u8]) -> Result<()> {
        let id = self.signed(headers, body)?;
        let version = headers.get("webhook-api-version").map(|value| value.as_bytes());
        let known = match version {
            Some(version) => version == API.as_bytes(),
            None => self.cfg().forwarded,
        };
        let event = serde_json::from_slice::<Value>(body).ok().filter(Value::is_object);
        let Some(event) = event.filter(|_| known) else {
            return Err(Error::forbidden("POLAR_VERSION_INVALID", "Ese aviso no se reconoce."));
        };
        if self.forget(id) {
            self.look_at(&event);
        }
        Ok(())
    }

    /// Whether this notice is new. Everything known is asked again after a new one.
    fn forget(&self, id: String) -> bool {
        let mut memory = self.0.memory.lock();
        let window = Duration::from_secs(2 * TOLERANCE as u64);
        while memory.notices.front().is_some_and(|(seen, _)| seen.elapsed() > window) {
            memory.notices.pop_front();
        }
        if memory.notices.iter().any(|(_, seen)| *seen == id) {
            return false;
        }
        memory.notices.push_back((Instant::now(), id));
        memory.epoch += 1;
        let now = Instant::now();
        memory.known.values_mut().for_each(|known| known.until = now);
        true
    }

    /// Asks right away about the workspace that a notice names, instead of when someone of it
    /// comes back.
    fn look_at(&self, event: &Value) {
        let names = ["/data/customer/external_id", "/data/external_id"];
        let named = names.iter().find_map(|place| event.pointer(place)?.as_str());
        if let Some(external) = named.filter(|external| self.owns(external)) {
            self.ask_behind(external.to_owned());
        }
    }

    /// Verifies the signature of a notice, as the Standard Webhooks convention writes it.
    fn signed(&self, headers: &HeaderMap, body: &[u8]) -> Result<String> {
        let invalid = || Error::forbidden("POLAR_SIGNATURE_INVALID", "La firma no es válida.");
        let text = |name: &str| headers.get(name).and_then(|value| value.to_str().ok());
        let (Some(id), Some(stamp), Some(signatures)) =
            (text("webhook-id"), text("webhook-timestamp"), text("webhook-signature"))
        else {
            return Err(invalid());
        };
        let sent: i64 = stamp.parse().map_err(|_| invalid())?;
        let away = At::now().timestamp().abs_diff(sent);
        if id.is_empty() || id.len() > 200 || away > TOLERANCE as u64 {
            return Err(invalid());
        }
        let mut mac =
            Hmac::<Sha256>::new_from_slice(self.cfg().webhook.expose()).map_err(|_| invalid())?;
        mac.update(format!("{id}.{stamp}.").as_bytes());
        mac.update(body);
        let expected = mac.finalize().into_bytes();
        let valid = signatures
            .split_whitespace()
            .filter_map(|one| STANDARD.decode(one.strip_prefix("v1,")?).ok())
            .any(|given| expected.as_slice().ct_eq(&given).into());
        if valid { Ok(id.to_owned()) } else { Err(invalid()) }
    }
}
