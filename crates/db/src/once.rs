//! A command with the same key runs once. Repeating it returns the first answer.

use serde::{Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use traza_kit::{Error, Result, canonical, digest};

use crate::Tx;

/// Caller-chosen idempotency key.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Key(String);

impl Key {
    pub fn new(value: impl Into<String>) -> Result<Self> {
        let value = value.into();
        let valid = (8..=128).contains(&value.len())
            && value.starts_with(|c: char| c.is_ascii_alphanumeric())
            && value
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b':' | b'-'));
        if valid { Ok(Self(value)) } else { Err(Self::required()) }
    }

    pub fn required() -> Error {
        Error::invalid(
            "IDEMPOTENCY_KEY_REQUIRED",
            "La solicitud necesita una clave Idempotency-Key de 8 a 128 caracteres.",
        )
    }

    pub fn random() -> Self {
        Self(uuid::Uuid::new_v4().to_string())
    }

    /// A key for one part of a larger command.
    #[must_use]
    pub fn part(&self, name: &str) -> Self {
        Self(digest(&json!([self.0, name])))
    }

    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl Tx<'_> {
    /// Runs `work` at most once for this key and person, and replays its stored answer.
    ///
    /// The answer is stored, so it must be small and must not contain secrets. For large
    /// records use [`Tx::once_id`].
    pub fn once<T: Serialize + DeserializeOwned>(
        &self,
        key: &Key,
        action: &str,
        request: &impl Serialize,
        work: impl FnOnce() -> Result<T>,
    ) -> Result<T> {
        let request_hash = digest(&json!({"action": action, "body": request}));
        if let Some(answer) = self.replay(key, &request_hash)? {
            return Ok(serde_json::from_value(answer)?);
        }
        let answer = work()?;
        self.receipt(key, action, &request_hash, &answer)?;
        Ok(answer)
    }

    /// Like [`Tx::once`], but stores only the identifier that `work` returns.
    pub fn once_id(
        &self,
        key: &Key,
        action: &str,
        request: &impl Serialize,
        work: impl FnOnce() -> Result<String>,
    ) -> Result<String> {
        self.once(key, action, request, work)
    }

    /// Whether this exact command already ran.
    pub fn done(&self, key: &Key, action: &str, request: &impl Serialize) -> Result<Option<Value>> {
        self.replay(key, &digest(&json!({"action": action, "body": request})))
    }

    fn replay(&self, key: &Key, request_hash: &str) -> Result<Option<Value>> {
        let (scope, person) = self.operation_scope();
        let row = self.one(
            "SELECT request_hash, response_json FROM app_operation
             WHERE tenant_scope = ? AND principal_id = ? AND key_hash = ?",
            (scope, person, digest(&key.0)),
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )?;
        let Some((stored, answer)) = row else { return Ok(None) };
        if stored != request_hash {
            return Err(Error::conflict(
                "IDEMPOTENCY_CONFLICT",
                "Esa clave ya se usó para una solicitud distinta.",
            ));
        }
        Ok(Some(serde_json::from_str(&answer)?))
    }

    fn receipt(
        &self,
        key: &Key,
        action: &str,
        request_hash: &str,
        answer: &impl Serialize,
    ) -> Result<()> {
        let (scope, person) = self.operation_scope();
        self.run(
            "INSERT INTO app_operation VALUES (?, ?, ?, ?, ?, ?, ?)",
            (scope, person, digest(&key.0), action, request_hash, canonical(answer), self.stamp()),
        )?;
        Ok(())
    }

    fn operation_scope(&self) -> (String, String) {
        let actor = self.actor();
        (
            actor.tenant.clone().unwrap_or_else(|| "__global__".into()),
            actor.principal.clone().unwrap_or_else(|| "__public__".into()),
        )
    }
}
