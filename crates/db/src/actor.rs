//! Who is acting. Roles grant permissions; permissions are checked inside the transaction.

use serde::{Deserialize, Serialize};
use traza_kit::{Error, Result};

/// Identity attached to a transaction.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Actor {
    pub principal: Option<String>,
    pub tenant: Option<String>,
    pub trace: String,
    /// Whether it may only look, whatever its roles allow.
    pub reads: bool,
    /// The program that acts for the person, such as an AI assistant that they connected.
    pub through: Option<String>,
}

impl Actor {
    pub const SYSTEM: &'static str = "svc_traza";

    pub fn person(principal: &str, tenant: Option<&str>, trace: &str) -> Self {
        Self {
            principal: Some(principal.into()),
            tenant: tenant.map(Into::into),
            trace: trace.into(),
            reads: false,
            through: None,
        }
    }

    /// Nobody signed in: public pages, shared reports, the login itself.
    pub fn public(trace: &str) -> Self {
        Self { principal: None, tenant: None, trace: trace.into(), reads: false, through: None }
    }

    /// Internal work started by the scheduler.
    pub fn system(job: &str) -> Self {
        Self {
            principal: Some(Self::SYSTEM.into()),
            tenant: None,
            trace: format!("{job}-{}", uuid::Uuid::new_v4().simple()),
            reads: false,
            through: None,
        }
    }

    /// The same actor when it may only look.
    #[must_use]
    pub fn reading(self) -> Self {
        Self { reads: true, ..self }
    }

    /// The same person when a program acts for them.
    #[must_use]
    pub fn through(self, program: &str) -> Self {
        Self { through: Some(program.into()), ..self }
    }

    /// The same actor working inside one workspace.
    #[must_use]
    pub fn within(&self, tenant: &str) -> Self {
        Self { tenant: Some(tenant.into()), ..self.clone() }
    }
}

/// An active identity as stored.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Principal {
    pub principal_id: String,
    /// `user`, `api_client` or `internal_service`.
    pub principal_type: String,
    pub tenant_id: Option<String>,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
}

impl Principal {
    pub fn can(&self, permission: &str) -> bool {
        self.permissions.iter().any(|held| held == "*" || held == permission)
    }
    pub fn has_role(&self, role: &str) -> bool {
        self.roles.iter().any(|held| held == role)
    }
}

/// A named set of permissions.
pub struct Role {
    pub code: &'static str,
    pub label: &'static str,
    pub permissions: &'static [&'static str],
}

const ANALYST: &[&str] = &[
    "agent:read",
    "agent:run",
    "case:create",
    "case:read",
    "case:write",
    "catalog:read",
    "entity:read",
    "geography:read",
    "investigation:read",
    "investigation:run",
    "kyb:request",
    "metric:execute",
    "metric:run",
    "private_list:screen",
    "query:execute",
    "query:run",
    "report:create",
    "report:read",
    "search:read",
    "support:write",
    "usage:read",
];

/// Every role that can be stored. `workspace_admin` extends `analyst`.
pub const ROLES: &[Role] = &[
    Role { code: "platform_admin", label: "Administración de la plataforma", permissions: &["*"] },
    Role {
        code: "workspace_admin",
        label: "Administración",
        permissions: &[
            "agent:read",
            "agent:run",
            "api_client:create",
            "api_client:revoke",
            "case:create",
            "case:lifecycle",
            "case:read",
            "case:write",
            "catalog:read",
            "entity:read",
            "geography:read",
            "identity:review",
            "investigation:read",
            "investigation:run",
            "kyb:request",
            "kyb:template",
            "membership:manage",
            "metric:execute",
            "metric:run",
            "policy:manage",
            "private_list:manage",
            "private_list:read",
            "private_list:screen",
            "query:execute",
            "query:run",
            "report:create",
            "report:read",
            "report:share",
            "search:read",
            "service_account:manage",
            "support:write",
            "usage:manage",
            "usage:read",
            "webhook:manage",
        ],
    },
    Role { code: "analyst", label: "Análisis", permissions: ANALYST },
    Role {
        code: "reviewer",
        label: "Revisión",
        permissions: &[
            "audit:read",
            "case:lifecycle",
            "case:read",
            "case:review",
            "case:write",
            "catalog:read",
            "entity:read",
            "geography:read",
            "identity:review",
            "investigation:read",
            "kyb:request",
            "metric:execute",
            "metric:run",
            "private_list:read",
            "private_list:screen",
            "quality:review",
            "report:read",
            "report:review",
            "report:share",
            "search:read",
            "support:write",
            "usage:read",
        ],
    },
    Role {
        code: "viewer",
        label: "Lectura",
        permissions: &[
            "agent:read",
            "case:read",
            "catalog:read",
            "entity:read",
            "geography:read",
            "investigation:read",
            "metric:execute",
            "metric:run",
            "report:read",
            "search:read",
            "support:write",
        ],
    },
    Role {
        code: "data_steward",
        label: "Custodia de datos",
        permissions: &[
            "audit:read",
            "catalog:read",
            "catalog:write",
            "entity:read",
            "geography:read",
            "metric:execute",
            "metric:run",
            "quality:review",
            "query:execute",
            "query:run",
            "search:read",
            "semantics:review",
            "source:operate",
            "support:write",
        ],
    },
    Role {
        code: "api_client",
        label: "Cliente de API",
        permissions: &[
            "agent:read",
            "agent:run",
            "catalog:read",
            "entity:read",
            "geography:read",
            "metric:run",
            "query:execute",
            "query:run",
            "report:create",
            "report:read",
            "search:read",
        ],
    },
    Role {
        code: "organization_provisioner",
        label: "Creación de organizaciones",
        permissions: &["organization:create"],
    },
    Role {
        code: "internal_service",
        label: "Servicio interno",
        permissions: &[
            "audit:append",
            "internal:agent_callback",
            "internal:decision_expiry",
            "internal:document_processing",
            "internal:draft_purge",
            "internal:investigation_executor",
            "internal:repeat_scheduler",
            "internal:report_callback",
            "internal:report_sensor",
            "internal:review_queue_backfill",
            "internal:webhook_dispatch",
            "query:execute",
            "query:run",
        ],
    },
];

/// Sorted union of the permissions of `roles`.
pub fn permissions_for<S: AsRef<str>>(roles: &[S]) -> Result<Vec<String>> {
    let mut permissions = std::collections::BTreeSet::new();
    for role in roles {
        let role = ROLES.iter().find(|known| known.code == role.as_ref()).ok_or_else(|| {
            Error::forbidden("ROLE_NOT_ALLOWED", "Uno de los roles no existe.")
                .with("role", role.as_ref())
        })?;
        permissions.extend(role.permissions.iter().map(|permission| (*permission).to_owned()));
    }
    Ok(permissions.into_iter().collect())
}

/// Permissions that change nothing in the workspace, besides the ones that end in `:read`.
const ASKING: [&str; 5] =
    ["metric:execute", "metric:run", "private_list:screen", "query:execute", "query:run"];

/// What is left of some permissions for whoever may only look, sorted.
pub fn looking(held: &[String]) -> Vec<String> {
    let every = held.iter().any(|one| one == "*");
    let all = ROLES.iter().flat_map(|role| role.permissions).copied();
    let looks = all.filter(|one| one.ends_with(":read") || ASKING.contains(one));
    let left = looks.filter(|one| every || held.iter().any(|mine| mine == one));
    let left: std::collections::BTreeSet<_> = left.map(str::to_owned).collect();
    left.into_iter().collect()
}
