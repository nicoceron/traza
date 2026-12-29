//! Who works in a workspace, with names people recognise.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};
use traza_kit::{At, Error, Result, digest};

use crate::{Principal, Tx, tx::json_column};

/// An active member of the workspace.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Person {
    pub principal_id: String,
    pub principal_type: String,
    pub name: String,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
}

impl Person {
    pub fn can(&self, permission: &str) -> bool {
        self.permissions.iter().any(|held| held == "*" || held == permission)
    }

    /// Someone who can answer for work, unlike the keys of other programs.
    pub fn human(&self) -> bool {
        self.principal_type == "user"
    }
}

/// Names of everyone who ever acted in a workspace, by principal.
#[derive(Debug, Clone, Default)]
pub struct Names(HashMap<String, String>);

impl Names {
    /// The person's name, or their identifier when nobody recorded a name.
    pub fn of<'a>(&'a self, principal: &'a str) -> &'a str {
        if principal == crate::Actor::SYSTEM {
            return "Traza";
        }
        self.0.get(principal).map_or(principal, String::as_str)
    }
}

const NAME: &str = "COALESCE(
    (SELECT display_name FROM identity_person n WHERE n.principal_id = p.principal_id),
    (SELECT display_name FROM identity_api_client c WHERE c.api_client_id = p.principal_id),
    (SELECT email FROM identity_membership m WHERE m.principal_id = p.principal_id),
    p.principal_id)";

impl Tx<'_> {
    /// Active members of the current workspace, by name.
    pub fn people(&self) -> Result<Vec<Person>> {
        self.all(
            &format!(
                "SELECT p.principal_id, p.principal_type, {NAME} AS name, p.roles_json,
                    p.permissions_json
                 FROM identity_principal p WHERE p.tenant_id = ? AND p.active = 1
                 ORDER BY fold(name), p.principal_id LIMIT 500"
            ),
            [self.tenant()?],
            |row| {
                Ok(Person {
                    principal_id: row.get(0)?,
                    principal_type: row.get(1)?,
                    name: row.get(2)?,
                    roles: json_column(row, 3)?,
                    permissions: json_column(row, 4)?,
                })
            },
        )
    }

    /// Names to show on a page, including people who left.
    pub fn names(&self) -> Result<Names> {
        let rows = self.all(
            &format!(
                "SELECT p.principal_id, {NAME} FROM identity_principal p WHERE p.tenant_id = ?"
            ),
            [self.tenant()?],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        Ok(Names(rows.into_iter().collect()))
    }

    /// Name to show for anyone who ever acted here, even if they left.
    pub fn name_of(&self, principal: &str) -> Result<String> {
        if principal == crate::Actor::SYSTEM {
            return Ok("Traza".into());
        }
        let name: Option<String> = self.value(
            &format!("SELECT {NAME} FROM identity_principal p WHERE p.principal_id = ?"),
            [principal],
        )?;
        Ok(name.unwrap_or_else(|| principal.to_owned()))
    }

    /// Who did something at an instant. When a program did it for them, it names both, as in
    /// «Ana con Claude».
    pub fn who(&self, names: &Names, principal: &str, at: At) -> Result<String> {
        let name = names.of(principal);
        let program: Option<String> = self.value(
            "SELECT program FROM written_through WHERE tenant_id = ? AND at = ? AND principal_id = ?",
            (self.tenant()?, at, principal),
        )?;
        Ok(program.map_or_else(|| name.to_owned(), |program| format!("{name} con {program}")))
    }

    pub fn rename_person(&self, principal: &str, name: &str) -> Result<()> {
        self.run(
            "INSERT INTO identity_person VALUES (?1, ?2, ?3)
             ON CONFLICT(principal_id) DO UPDATE SET display_name = ?2, updated_at = ?3",
            (principal, name, self.now()),
        )?;
        Ok(())
    }

    /// Someone who can act in this workspace today, and a digest of their access.
    pub fn member(&self, principal: &str) -> Result<(Principal, String)> {
        let tenant = self.tenant()?;
        let unavailable =
            || Error::invalid("ASSIGNMENT_MEMBER_UNAVAILABLE", "Esa persona ya no tiene acceso.");
        let found = self
            .one(
                "SELECT principal_type, roles_json, permissions_json FROM identity_principal
                 WHERE principal_id = ? AND tenant_id = ? AND active = 1
                   AND principal_type <> 'internal_service'",
                (principal, tenant),
                |row| {
                    Ok(Principal {
                        principal_id: principal.to_owned(),
                        principal_type: row.get(0)?,
                        tenant_id: Some(tenant.to_owned()),
                        roles: json_column(row, 1)?,
                        permissions: json_column(row, 2)?,
                    })
                },
            )?
            .ok_or_else(unavailable)?;
        let client = self.one(
            "SELECT active, expires_at, revoked_at FROM identity_api_client
             WHERE api_client_id = ? AND tenant_id = ?",
            (principal, tenant),
            |row| {
                Ok((
                    row.get::<_, bool>(0)?,
                    row.get::<_, Option<At>>(1)?,
                    row.get::<_, Option<At>>(2)?,
                ))
            },
        )?;
        if let Some((active, expires, revoked)) = &client
            && (!active || revoked.is_some() || expires.is_some_and(|end| end <= self.now()))
        {
            return Err(unavailable());
        }
        let binding = digest(&serde_json::json!({"principal": found, "credential": client}));
        Ok((found, binding))
    }
}
