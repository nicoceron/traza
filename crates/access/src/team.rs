//! The people of a workspace, whichever way each one gets in: with an account of the sign-in
//! provider, with a one-time link or by sharing the computer.

use serde_json::json;
use traza_db::{Key, Row, Tx, rusqlite};
use traza_kit::{Error, Result, Str, digest, text::fold};

use crate::{
    link,
    local::{self, OWNER, TENANT},
    members::{self, Role, UpdateMember},
    session::event,
};

pub(crate) struct Mate {
    pub id: String,
    pub name: String,
    pub email: Option<String>,
    roles: Vec<String>,
    /// Empty for people who can do everything.
    pub role: Option<Role>,
    pub active: bool,
    /// State this row was read in. A change quotes it, so two people do not overwrite each other.
    pub seen: String,
    /// Signs in with the provider.
    pub member: bool,
    /// Pays the subscription of the workspace.
    pub pays: bool,
}

const MATE: &str =
    "SELECT p.principal_id, COALESCE(n.display_name, m.email, p.principal_id) AS name,
        m.email, p.roles_json, p.active, m.version, b.owner_id IS NOT NULL
     FROM identity_principal p
     LEFT JOIN identity_membership m ON m.principal_id = p.principal_id
     LEFT JOIN identity_person n ON n.principal_id = p.principal_id
     LEFT JOIN billing_workspace b ON b.owner_id = p.principal_id
     WHERE p.tenant_id = ? AND p.principal_type = 'user'";

impl Mate {
    fn read(row: &Row<'_>) -> rusqlite::Result<Self> {
        let roles: String = row.get(3)?;
        let roles: Vec<String> = serde_json::from_str(&roles).unwrap_or_default();
        let active: bool = row.get(4)?;
        let version: Option<i64> = row.get(5)?;
        let state = || digest(&json!([roles, active]));
        Ok(Self {
            id: row.get(0)?,
            name: row.get(1)?,
            email: row.get(2)?,
            role: if let [only] = &roles[..] { Role::parse(only) } else { None },
            active,
            seen: version.map_or_else(state, |version| version.to_string()),
            member: version.is_some(),
            pays: row.get(6)?,
            roles,
        })
    }

    /// Manages the people and the keys of the workspace, or did while they had access.
    pub fn administers(&self) -> bool {
        self.role.is_none_or(|role| role == Role::Admin)
    }
}

/// Everyone who has or had access, active people first.
pub(crate) fn everyone(tx: &Tx) -> Result<Vec<Mate>> {
    let sql = format!("{MATE} ORDER BY p.active DESC, fold(name), p.principal_id LIMIT 1000");
    tx.all(&sql, [tx.tenant()?], Mate::read)
}

pub(crate) fn mate(tx: &Tx, id: &str) -> Result<Mate> {
    let sql = format!("{MATE} AND p.principal_id = ?");
    tx.one(&sql, (tx.tenant()?, id), Mate::read)?.ok_or_else(members::missing)
}

/// What to change of someone's access. What is empty stays as it was.
pub(crate) struct Change {
    pub role: Option<Role>,
    pub active: Option<bool>,
    /// State of the person when whoever decides was looking at them.
    pub seen: String,
}

/// Changes what someone may do, or takes their access away or gives it back.
pub(crate) fn change(tx: &Tx, id: &str, change: &Change) -> Result<Mate> {
    tx.require("membership:manage")?;
    let mate = mate(tx, id)?;
    if mate.seen != change.seen {
        return Err(members::changed());
    }
    let active = change.active.unwrap_or(mate.active);
    let role = change.role.or(mate.role);
    if let (true, Some(role)) = (mate.member, role) {
        let expected_version = mate.seen.parse().map_err(Error::internal)?;
        members::update(tx, id, &UpdateMember { role, active, expected_version })?;
        return Ok(mate);
    }
    if id == OWNER {
        return Err(Error::conflict(
            "INSTALLATION_OWNER_REQUIRED",
            "Esta persona es dueña de la instalación y conserva todo el acceso.",
        ));
    }
    not_above(tx, &mate)?;
    let roles = change.role.map_or(mate.roles.clone(), |role| vec![role.to_string()]);
    members::allow(tx, tx.tenant()?, id, &roles, active)?;
    tx.audit(event("identity_person_changed", id).meta("roles", &roles).meta("active", active))?;
    Ok(mate)
}

/// People who can do everything answer only to someone who also can.
fn not_above(tx: &Tx, mate: &Mate) -> Result<()> {
    if mate.role.is_some() || tx.can("*") {
        return Ok(());
    }
    Err(Error::forbidden("PERMISSION_DENIED", "Esa persona puede hacer más que tú."))
}

/// A one-time link for someone who has no account with a provider. It is as good as being that
/// person, which is why nobody can make one for people who enter with their own account.
pub(crate) fn entry_link(tx: &Tx, id: &str) -> Result<(Mate, String)> {
    tx.require("membership:manage")?;
    let mate = mate(tx, id)?;
    not_above(tx, &mate)?;
    if mate.member || !mate.active {
        return Err(Error::conflict(
            "ENTRY_LINK_UNAVAILABLE",
            "Solo las personas activas que no usan una cuenta propia entran con un enlace.",
        ));
    }
    let path = link::send(tx, id)?;
    Ok((mate, path))
}

pub(crate) fn by_invitation() -> Error {
    Error::conflict("INVITATION_REQUIRED", "En este espacio la gente entra con una invitación.")
}

/// Adds someone who has no account with a provider, and returns their identifier. Only the
/// workspace of the installation has people like that. In any other one a person proves who they
/// are, and nobody can be added on their behalf.
pub(crate) fn add(tx: &Tx, name: &Str<1, 120>, role: Role, key: &Key) -> Result<String> {
    tx.require("membership:manage")?;
    if tx.tenant()? != TENANT {
        return Err(by_invitation());
    }
    tx.once_id(key, "identity.person_add", &json!({"name": name, "role": role}), || {
        free(tx, name, "")?;
        let id = tx.id("usr");
        local::add_person(tx, &id, name, role.as_str())?;
        tx.audit(event("identity_person_added", &id).meta("role", role))?;
        Ok(id)
    })
}

/// People choose their own name. Whoever manages the workspace can correct anyone's.
pub(crate) fn rename(tx: &Tx, id: &str, name: &Str<1, 120>) -> Result<()> {
    if id != tx.principal_id()? {
        tx.require("membership:manage")?;
    }
    mate(tx, id)?;
    free(tx, name, id)?;
    tx.rename_person(id, name)?;
    tx.audit(event("identity_person_renamed", id))?;
    Ok(())
}

/// Refuses a name for `id` when [`clash`] has something against it.
pub(crate) fn free(tx: &Tx, name: &str, id: &str) -> Result<()> {
    match clash(tx, name, id)? {
        Some(reason) => Err(Error::conflict("NAME_TAKEN", reason).on("name")),
        None => Ok(()),
    }
}

/// Why `id` cannot use a name. The history says by name who did each thing, so a name belongs to
/// one person, also after they lose their access, and nobody passes for Traza or for no one.
pub(crate) fn clash(tx: &Tx, name: &str, id: &str) -> Result<Option<&'static str>> {
    let tricky = name.contains(is_hidden);
    let name = reads(name);
    if tricky || name.is_empty() {
        return Ok(Some("Escribe un nombre con letras y sin signos invisibles."));
    }
    if name == reads("Traza") {
        return Ok(Some("Con ese nombre firma Traza lo que hace sola. Usa otro."));
    }
    let sql = format!("{MATE} AND p.principal_id <> ? ORDER BY p.active DESC");
    let others = tx.all(&sql, (tx.tenant()?, id), Mate::read)?;
    let same = others.iter().find(|mate| {
        reads(&mate.name) == name || mate.email.as_ref().is_some_and(|email| reads(email) == name)
    });
    Ok(same.map(|mate| match mate.active {
        true => "Ya hay alguien con ese nombre.",
        false => {
            "Ese nombre es de alguien que ya no tiene acceso. Usa otro, o devuélvele el acceso \
             si es la misma persona."
        }
    }))
}

/// Signs that take no space, and the ones that show letters in another order.
fn is_hidden(sign: char) -> bool {
    matches!(sign, '\u{200b}'..='\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2060}'..='\u{206f}' | '\u{feff}')
}

/// What is left of a name for whoever reads it fast, without accents, spaces or signs.
fn reads(name: &str) -> String {
    fold(name).chars().filter(|c| c.is_alphanumeric()).collect()
}
