//! Append-only history. Each event carries the digest of the previous one in its workspace,
//! so removing or editing an event breaks the chain.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use traza_kit::{At, Error, Page, Result, canon, canonical, cursor_decode, digest};

use crate::{Actor, Db, Tx, tx::parse};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct HashRef {
    pub algorithm: String,
    pub hex_digest: String,
}

impl HashRef {
    pub fn new(hex_digest: impl Into<String>) -> Self {
        Self { algorithm: "sha256".into(), hex_digest: hex_digest.into() }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ResourceRef {
    pub resource_type: String,
    pub resource_id: String,
    #[serde(default)]
    pub tenant_id: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AuditInput {
    pub event_type: String,
    pub action: String,
    pub resource: ResourceRef,
    pub decision: String,
    pub reason_code: Option<String>,
    #[serde(default)]
    pub metadata: Map<String, Value>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AuditEvent {
    pub audit_event_id: String,
    pub tenant_id: Option<String>,
    pub principal_id: String,
    pub trace_id: String,
    pub event: AuditInput,
    pub prior_event_hash: Option<HashRef>,
    pub event_hash: HashRef,
    pub created_at: At,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ChainCheck {
    pub tenant_id: String,
    /// `pass` or `fail`.
    pub status: String,
    pub checked_count: u64,
    pub broken_event_id: Option<String>,
}

/// Something worth remembering. Built with [`Event::new`] and written with [`Tx::audit`].
pub struct Event(AuditInput);

impl Event {
    /// `kind` is the stable event name, `verb` what was done to the record.
    pub fn new(kind: &str, verb: &str, resource_type: &str, resource_id: &str) -> Self {
        Self(AuditInput {
            event_type: kind.into(),
            action: verb.into(),
            resource: ResourceRef {
                resource_type: resource_type.into(),
                resource_id: resource_id.into(),
                tenant_id: None,
            },
            decision: "allowed".into(),
            reason_code: None,
            metadata: Map::new(),
        })
    }

    #[must_use]
    pub fn meta(mut self, key: &str, value: impl Serialize) -> Self {
        self.0.metadata.insert(key.into(), serde_json::to_value(value).unwrap_or(Value::Null));
        self
    }

    #[must_use]
    pub fn reason(mut self, code: impl Into<String>) -> Self {
        self.0.reason_code = Some(code.into());
        self
    }

    #[must_use]
    pub fn denied(mut self) -> Self {
        self.0.decision = "denied".into();
        self
    }

    /// For an order an operator carries out, not a request somebody allows.
    #[must_use]
    pub fn applied(mut self) -> Self {
        self.0.decision = "applied".into();
        self
    }
}

impl Tx<'_> {
    /// Appends an event to the history of the current workspace and returns its identifier.
    pub fn audit(&self, event: Event) -> Result<String> {
        let mut input = event.0;
        let principal = self.principal_id()?.to_owned();
        let tenant = self.actor().tenant.clone();
        input.resource.tenant_id.clone_from(&tenant);
        if let Some(program) = &self.actor().through {
            input.metadata.insert("through".into(), json!(program));
            if let Some(tenant) = &tenant {
                self.run(
                    "INSERT OR IGNORE INTO written_through VALUES (?, ?, ?, ?)",
                    (tenant, self.now(), &principal, program),
                )?;
            }
        }
        let scope = tenant.clone().unwrap_or_else(|| "__global__".into());
        let prior: Option<String> = self.value(
            "SELECT event_hash FROM audit_audit_event WHERE tenant_scope = ?
             ORDER BY sequence DESC LIMIT 1",
            [&scope],
        )?;
        let id = self.id("audit");
        let unsealed = json!({
            "audit_event_id": id,
            "tenant_id": tenant,
            "principal_id": principal,
            "trace_id": self.actor().trace,
            "event": input,
            "prior_event_hash": prior.as_deref().map(HashRef::new),
            "created_at": self.now(),
        });
        let hash = digest(&unsealed);
        let mut sealed = unsealed;
        sealed["event_hash"] = json!(HashRef::new(&hash));
        self.run(
            "INSERT INTO audit_audit_event (audit_event_id, tenant_scope, tenant_id, principal_id,
                resource_type, resource_id, prior_event_hash, event_hash, created_at, payload_json)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                &id,
                scope,
                tenant,
                principal,
                input.resource.resource_type,
                input.resource.resource_id,
                prior,
                hash,
                self.now(),
                canonical(&sealed),
            ),
        )?;
        Ok(id)
    }

    /// History of one record, newest first.
    pub fn history(
        &self,
        resource_type: &str,
        resource_id: &str,
        cursor: Option<&str>,
        limit: usize,
    ) -> Result<Page<AuditEvent>> {
        let tenant = self.tenant()?;
        let scope = format!("audit:{tenant}:{resource_type}:{resource_id}");
        let before = match cursor_decode(cursor, &scope)? {
            Some(values) => values.first().and_then(|value| value.parse().ok()).unwrap_or(0),
            None => i64::MAX,
        };
        let rows = self.all(
            "SELECT sequence, payload_json FROM audit_audit_event
             WHERE tenant_scope = ? AND resource_type = ? AND resource_id = ? AND sequence < ?
             ORDER BY sequence DESC LIMIT ?",
            (tenant, resource_type, resource_id, before, limit as i64 + 1),
            |row| Ok((row.get::<_, i64>(0)?, row.get::<_, String>(1)?)),
        )?;
        let page = Page::from_rows(rows, limit, &scope, |row| vec![row.0.to_string()]);
        let items = page.items.iter().map(|(_, text)| parse(text)).collect::<Result<_>>()?;
        Ok(Page { items, next_cursor: page.next_cursor })
    }

    /// Follows the history of the current workspace from its first event.
    pub fn verify_history(&self) -> Result<ChainCheck> {
        self.require("audit:read")?;
        self.follow(self.tenant()?)
    }

    fn follow(&self, scope: &str) -> Result<ChainCheck> {
        let mut check = ChainCheck {
            tenant_id: scope.to_owned(),
            status: "pass".into(),
            checked_count: 0,
            broken_event_id: None,
        };
        let mut previous: Option<String> = None;
        self.each(
            "SELECT audit_event_id, prior_event_hash, event_hash, payload_json
             FROM audit_audit_event WHERE tenant_scope = ? ORDER BY sequence",
            [scope],
            |row| {
                let hash: String = row.get(2)?;
                let linked = row.get::<_, Option<String>>(1)? == previous;
                let sealed =
                    canon::verify_sealed(&row.get::<_, String>(3)?, "event_hash", &hash).is_ok();
                if !linked || !sealed {
                    check.status = "fail".into();
                    check.broken_event_id = Some(row.get(0)?);
                    return Ok(false);
                }
                previous = Some(hash);
                check.checked_count += 1;
                Ok(true)
            },
        )?;
        Ok(check)
    }
}

impl Db {
    /// Follows the history of every workspace, for whoever looks after the installation.
    pub fn check_histories(&self) -> Result<Vec<ChainCheck>> {
        self.read(&Actor::system("check"), |tx| {
            let scopes: Vec<String> = tx.values(
                "SELECT DISTINCT tenant_scope FROM audit_audit_event ORDER BY tenant_scope",
                [],
            )?;
            scopes.iter().map(|scope| tx.follow(scope)).collect()
        })
    }
}

/// Stores a document that must keep its own digest, and returns both.
pub fn sealed(value: &impl Serialize, field: &str) -> Result<(String, String)> {
    let value = serde_json::to_value(value)?;
    if !value.is_object() {
        return Err(Error::internal("only objects can be sealed"));
    }
    let (value, hash) = canon::seal(value, field);
    Ok((canonical(&value), hash))
}
