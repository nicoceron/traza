use rusqlite::{Connection, OptionalExtension, Params, Row};
use serde::{Serialize, de::DeserializeOwned};
use traza_kit::{At, Error, Result, canonical};

use crate::{Actor, Principal, actor::looking, permissions_for};

/// One transaction, bound to the person acting and their workspace.
pub struct Tx<'c> {
    conn: &'c Connection,
    actor: Actor,
    principal: Option<Principal>,
    now: At,
    writable: bool,
}

impl<'c> Tx<'c> {
    pub(crate) fn new(conn: &'c Connection, actor: &Actor, writable: bool) -> Result<Self> {
        let mut tx = Self { conn, actor: actor.clone(), principal: None, now: At::now(), writable };
        tx.principal = tx.load_principal()?;
        Ok(tx)
    }

    /// Identity is read again in every transaction, so a revoked person stops at once.
    fn load_principal(&self) -> Result<Option<Principal>> {
        let Some(id) = &self.actor.principal else { return Ok(None) };
        if id == Actor::SYSTEM {
            return Ok(Some(Principal {
                principal_id: id.clone(),
                principal_type: "internal_service".into(),
                tenant_id: None,
                roles: vec!["internal_service".into()],
                permissions: permissions_for(&["internal_service"])?,
            }));
        }
        let mut principal = self
            .one(
                "SELECT principal_type, tenant_id, roles_json, permissions_json
                 FROM identity_principal WHERE principal_id = ? AND active = 1",
                [id],
                |row| {
                    Ok(Principal {
                        principal_id: id.clone(),
                        principal_type: row.get(0)?,
                        tenant_id: row.get(1)?,
                        roles: json_column(row, 2)?,
                        permissions: json_column(row, 3)?,
                    })
                },
            )?
            .ok_or_else(|| {
                Error::unauthorized("PRINCIPAL_INACTIVE", "Tu acceso ya no está activo.")
            })?;
        if let Some(tenant) = &self.actor.tenant
            && principal.tenant_id.as_ref() != Some(tenant)
            && principal.principal_type != "internal_service"
        {
            return Err(scope_mismatch());
        }
        if self.actor.reads {
            principal.permissions = looking(&principal.permissions);
        }
        Ok(Some(principal))
    }

    pub fn actor(&self) -> &Actor {
        &self.actor
    }

    /// Instant of this transaction. Use it for every timestamp written here.
    pub fn now(&self) -> At {
        self.now
    }

    /// New identifier such as `case_5f0c…`.
    pub fn id(&self, prefix: &str) -> String {
        format!("{prefix}_{}", uuid::Uuid::new_v4())
    }

    pub fn principal(&self) -> Result<&Principal> {
        self.principal
            .as_ref()
            .ok_or_else(|| Error::unauthorized("UNAUTHORIZED", "Inicia sesión para continuar."))
    }

    pub fn principal_id(&self) -> Result<&str> {
        self.principal().map(|principal| principal.principal_id.as_str())
    }

    /// The workspace in use. Every query on workspace data must filter by it.
    pub fn tenant(&self) -> Result<&str> {
        self.principal()?;
        self.actor.tenant.as_deref().ok_or_else(|| {
            Error::unauthorized("TENANT_CONTEXT_REQUIRED", "Elige un espacio de trabajo.")
        })
    }

    pub fn can(&self, permission: &str) -> bool {
        self.principal.as_ref().is_some_and(|principal| principal.can(permission))
    }

    pub fn require(&self, permission: &str) -> Result<()> {
        if self.principal()?.can(permission) {
            return Ok(());
        }
        Err(Error::forbidden("PERMISSION_DENIED", "Tu rol no permite esta acción.")
            .with("permission", permission))
    }

    /// The same transaction acting as internal work inside `tenant`.
    pub fn as_system(&self, tenant: &str) -> Result<Tx<'c>> {
        let mut tx = self.acting(Actor::SYSTEM, tenant)?;
        tx.actor.through = None;
        Ok(tx)
    }

    /// The same transaction acting as someone whose identity was just proven, to record how they
    /// got in. It fails when that person cannot act in `tenant`.
    pub fn as_person(&self, principal: &str, tenant: &str) -> Result<Tx<'c>> {
        self.acting(principal, tenant)
    }

    fn acting(&self, principal: &str, tenant: &str) -> Result<Tx<'c>> {
        let actor = Actor {
            principal: Some(principal.into()),
            tenant: Some(tenant.into()),
            ..self.actor.clone()
        };
        let mut tx =
            Tx { conn: self.conn, actor, principal: None, now: self.now, writable: self.writable };
        tx.principal = tx.load_principal()?;
        Ok(tx)
    }

    /// The same transaction acting for someone outside the workspace who holds one link and no
    /// permission at all. `id` names that link in the history.
    pub fn as_guest(&self, tenant: &str, id: &str) -> Tx<'c> {
        Tx {
            conn: self.conn,
            actor: Actor {
                principal: Some(id.into()),
                tenant: Some(tenant.into()),
                trace: self.actor.trace.clone(),
                reads: self.actor.reads,
                through: None,
            },
            principal: Some(Principal {
                principal_id: id.into(),
                principal_type: "capability".into(),
                tenant_id: Some(tenant.into()),
                roles: Vec::new(),
                permissions: Vec::new(),
            }),
            now: self.now,
            writable: self.writable,
        }
    }

    /// First row, if any.
    pub fn one<T>(
        &self,
        sql: &str,
        params: impl Params,
        map: impl FnOnce(&Row<'_>) -> rusqlite::Result<T>,
    ) -> Result<Option<T>> {
        Ok(self.conn.prepare_cached(sql)?.query_row(params, map).optional()?)
    }

    pub fn all<T>(
        &self,
        sql: &str,
        params: impl Params,
        map: impl FnMut(&Row<'_>) -> rusqlite::Result<T>,
    ) -> Result<Vec<T>> {
        Ok(self.conn.prepare_cached(sql)?.query_map(params, map)?.collect::<Result<_, _>>()?)
    }

    /// Visits rows one by one, for readings that may not fit in memory. It stops when `visit`
    /// answers `false`.
    pub fn each(
        &self,
        sql: &str,
        params: impl Params,
        mut visit: impl FnMut(&Row<'_>) -> Result<bool>,
    ) -> Result<()> {
        let mut statement = self.conn.prepare_cached(sql)?;
        let mut rows = statement.query(params)?;
        while let Some(row) = rows.next()? {
            if !visit(row)? {
                break;
            }
        }
        Ok(())
    }

    /// First column of the first row.
    pub fn value<T: rusqlite::types::FromSql>(
        &self,
        sql: &str,
        params: impl Params,
    ) -> Result<Option<T>> {
        self.one(sql, params, |row| row.get(0))
    }

    /// First column of every row.
    pub fn values<T: rusqlite::types::FromSql>(
        &self,
        sql: &str,
        params: impl Params,
    ) -> Result<Vec<T>> {
        self.all(sql, params, |row| row.get(0))
    }

    pub fn count(&self, sql: &str, params: impl Params) -> Result<i64> {
        Ok(self.value(sql, params)?.unwrap_or(0))
    }

    pub fn exists(&self, sql: &str, params: impl Params) -> Result<bool> {
        Ok(self.conn.prepare_cached(sql)?.exists(params)?)
    }

    /// Reads the JSON document in the first column.
    pub fn doc<T: DeserializeOwned>(&self, sql: &str, params: impl Params) -> Result<Option<T>> {
        self.value::<String>(sql, params)?.map(|text| parse(&text)).transpose()
    }

    /// Reads a JSON document from every row.
    pub fn docs<T: DeserializeOwned>(&self, sql: &str, params: impl Params) -> Result<Vec<T>> {
        self.values::<String>(sql, params)?.iter().map(|text| parse(text)).collect()
    }

    /// Runs one statement and returns how many rows changed.
    pub fn run(&self, sql: &str, params: impl Params) -> Result<usize> {
        if !self.writable {
            return Err(Error::internal("write attempted inside a read transaction"));
        }
        Ok(self.conn.prepare_cached(sql)?.execute(params)?)
    }

    /// Runs a guarded update that must touch exactly one row.
    pub fn run_one(
        &self,
        sql: &str,
        params: impl Params,
        stale: impl FnOnce() -> Error,
    ) -> Result<()> {
        if self.run(sql, params)? == 1 { Ok(()) } else { Err(stale()) }
    }

    pub fn setting<T: DeserializeOwned>(&self, name: &str) -> Result<Option<T>> {
        self.doc("SELECT value_json FROM app_setting WHERE name = ?", [name])
    }

    pub fn set_setting(&self, name: &str, value: &impl Serialize) -> Result<()> {
        self.run(
            "INSERT INTO app_setting VALUES (?1, ?2, ?3)
             ON CONFLICT(name) DO UPDATE SET value_json = ?2, updated_at = ?3",
            (name, canonical(value), self.now),
        )?;
        Ok(())
    }
}

/// Parses a stored document. Damage is an integrity fault, not a bad request.
pub(crate) fn parse<T: DeserializeOwned>(text: &str) -> Result<T> {
    serde_json::from_str(text).map_err(|error| {
        tracing::error!(%error, target = std::any::type_name::<T>(), "stored document unreadable");
        Error::internal(format!("stored {}: {error}", std::any::type_name::<T>()))
    })
}

pub fn json_column<T: DeserializeOwned>(row: &Row<'_>, index: usize) -> rusqlite::Result<T> {
    let text: String = row.get(index)?;
    serde_json::from_str(&text).map_err(|error| {
        rusqlite::Error::FromSqlConversionFailure(
            index,
            rusqlite::types::Type::Text,
            Box::new(error),
        )
    })
}

fn scope_mismatch() -> Error {
    Error::forbidden("TENANT_SCOPE_MISMATCH", "Ese registro pertenece a otro espacio de trabajo.")
}
