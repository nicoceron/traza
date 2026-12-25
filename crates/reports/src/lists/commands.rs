//! What a person can do with a list: create it, change its data and edit one entry. The history
//! keeps identifiers, counts and digests, never what an entry says.

use chrono::{Datelike, NaiveDate};
use serde::Serialize;
use serde_json::json;
use traza_cases::request_hash;
use traza_db::{Key, Tx};
use traza_kit::{Error, Result, digest};

use super::{
    model::{
        Change, ChangeList, Changed, CreateList, EditEntry, EntryAction, EntryContent, EntryStatus,
        ListAction, ListStatus, Metadata, PrivateList, Source,
    },
    reading,
    store::{self, card, scope, version},
    writing::{EntryChange, MANAGE, NextCard, commit, duplicate, finish, write_card},
};

/// The answer of a command that already ran with this key.
pub fn replay(tx: &Tx, key: &Key, action: &str, body: &impl Serialize) -> Result<Option<Changed>> {
    let request = request_hash(action, body);
    match operation(tx, key.as_str(), &request) {
        Ok(answer) => Ok(Some(answer)),
        Err(error) if error.is("PRIVATE_LIST_OPERATION_NOT_FOUND") => Ok(None),
        Err(error) => Err(error),
    }
}

/// What a command wrote, for who sent it and lost the answer.
pub fn operation(tx: &Tx, key: &str, request: &str) -> Result<Changed> {
    let tenant = scope(tx, MANAGE)?;
    let row = tx.one(
        "SELECT principal_id, request_sha256, list_id, list_revision, version
         FROM private_list_operation WHERE tenant_id = ? AND key_hash = ?",
        (tenant, digest(&key)),
        |row| {
            let text = |at| row.get::<_, String>(at);
            Ok((text(0)?, text(1)?, text(2)?, row.get::<_, i64>(3)?, row.get::<_, Option<i64>>(4)?))
        },
    )?;
    let Some((person, stored, list, revision, number)) = row else {
        return Err(Error::missing(
            "PRIVATE_LIST_OPERATION_NOT_FOUND",
            "Ese cambio todavía no se ha guardado.",
        ));
    };
    if person != tx.principal_id()? || stored != request {
        return Err(Error::conflict(
            "PRIVATE_LIST_OPERATION_MISMATCH",
            "Esa clave ya se usó para otro cambio.",
        ));
    }
    Ok(Changed {
        list: card(tx, &list, Some(revision))?,
        version: number.map(|number| version(tx, &list, number)).transpose()?,
    })
}

/// Someone with access answers for the list, and it is kept for ten years at most.
fn check_metadata(tx: &Tx, metadata: &Metadata) -> Result<()> {
    let owner: Option<bool> = tx.value(
        "SELECT active FROM identity_principal WHERE principal_id = ? AND tenant_id = ?",
        (metadata.owner_id.as_str(), tx.tenant()?),
    )?;
    if owner != Some(true) {
        return Err(Error::invalid(
            "PRIVATE_LIST_OWNER_INVALID",
            "Elige como responsable a alguien que trabaje hoy en este espacio.",
        )
        .on("owner_id"));
    }
    let today = tx.now().date();
    let last = today.with_year(today.year() + 10).unwrap_or(today);
    if !(today..=last).contains(&metadata.retain_until) {
        return Err(Error::invalid(
            "PRIVATE_LIST_RETENTION_INVALID",
            "La fecha hasta la que se conserva debe estar entre hoy y dentro de diez años.",
        )
        .on("retain_until"));
    }
    Ok(())
}

pub fn create(tx: &Tx, body: &CreateList, key: &Key) -> Result<Changed> {
    scope(tx, MANAGE)?;
    if let Some(answer) = replay(tx, key, "create", body)? {
        return Ok(answer);
    }
    check_metadata(tx, &body.metadata)?;
    let next = NextCard {
        change: Change::Created,
        reason: &body.reason,
        metadata: Some(&body.metadata),
        content: None,
    };
    let list = write_card(tx, None, &tx.id("plist"), &next)?;
    let command = (key, "create", request_hash("create", body));
    finish(tx, command, "created", json!({}), Changed { list, version: None })
}

fn stale() -> Error {
    Error::conflict(
        "PRIVATE_LIST_VERSION_CONFLICT",
        "Otra persona cambió esta lista mientras la editabas. Ábrela de nuevo.",
    )
}

fn retired() -> Error {
    Error::conflict("PRIVATE_LIST_RETIRED", "La lista está retirada y ya no se puede cambiar.")
}

fn expired() -> Error {
    Error::conflict(
        "PRIVATE_LIST_EXPIRED",
        "El plazo para conservar esta lista terminó. Solo se puede retirar.",
    )
}

pub fn change(tx: &Tx, id: &str, body: &ChangeList, key: &Key) -> Result<Changed> {
    scope(tx, MANAGE)?;
    let action = format!("change:{id}");
    if let Some(answer) = replay(tx, key, &action, body)? {
        return Ok(answer);
    }
    let prior = card(tx, id, None)?;
    if prior.revision != body.expected_revision {
        return Err(stale());
    }
    if prior.status == ListStatus::Retired {
        return Err(retired());
    }
    if body.action != ListAction::Retire && prior.expired(tx.now().date()) {
        return Err(expired());
    }
    if let Some(metadata) = &body.metadata {
        if metadata.purpose_code != prior.metadata.purpose_code {
            return Err(Error::invalid(
                "PRIVATE_LIST_PURPOSE_IMMUTABLE",
                "El uso de una lista no cambia. Crea otra lista para el uso nuevo.",
            ));
        }
        if *metadata == prior.metadata {
            return Err(unchanged());
        }
        check_metadata(tx, metadata)?;
    }
    let (change, event) = match body.action {
        ListAction::Update => (Change::Updated, "updated"),
        ListAction::ConfirmReview => (Change::Reviewed, "reviewed"),
        ListAction::Retire => (Change::Retired, "retired"),
    };
    let next =
        NextCard { change, reason: &body.reason, metadata: body.metadata.as_ref(), content: None };
    let list = write_card(tx, Some(&prior), id, &next)?;
    let command = (key, "change", request_hash(&action, body));
    finish(tx, command, event, json!({}), Changed { list, version: None })
}

fn unchanged() -> Error {
    Error::invalid("PRIVATE_LIST_UNCHANGED", "No cambiaste nada.")
}

/// Refuses to change a list that was retired or whose term ended.
pub fn ready(card: &PrivateList, today: NaiveDate) -> Result<()> {
    if card.status == ListStatus::Retired {
        return Err(retired());
    }
    if card.expired(today) { Err(expired()) } else { Ok(()) }
}

/// The list as it is now, open to changes, at the version the person was looking at.
pub fn current(tx: &Tx, id: &str, expected: i64) -> Result<PrivateList> {
    let card = card(tx, id, None)?;
    ready(&card, tx.now().date())?;
    if card.content_version == expected { Ok(card) } else { Err(stale()) }
}

/// Reads what a person wrote for one entry, with every problem in plain words.
pub fn written(tx: &Tx, body: &EditEntry) -> Result<EntryContent> {
    let draft = body.entry.as_ref().ok_or_else(|| Error::internal("an entry was checked"))?;
    let read = reading::read(draft.cells(), tx.now().date(), None);
    read.content.ok_or_else(|| {
        let says = |code: &String| traza_kit::error::explain(code).unwrap_or_default();
        let messages: Vec<_> = read.errors.iter().map(says).collect();
        let error = Error::invalid("PRIVATE_LIST_ENTRY_INVALID", messages.join(" "));
        let error = match read.errors.first().and_then(|code| field_of(code)) {
            Some(field) => error.on(field),
            None => error,
        };
        error.with("errors", read.errors.clone())
    })
}

/// The field of the form a problem belongs to.
fn field_of(code: &str) -> Option<&'static str> {
    Some(match code {
        "ROW_NIT_INVALID" | "ROW_NIT_FORMAT" | "ROW_NIT_OUTSIDE_SCOPE" | "ROW_DV_MISMATCH" => {
            "identifier"
        }
        "ROW_NAME_REQUIRED" | "ROW_NAMES_INVALID" => "primary_name",
        "ROW_CATEGORY_REQUIRED" => "category",
        "ROW_ALIAS_LIMIT" => "aliases",
        "ROW_VALID_UNTIL_INVALID" | "ROW_VALID_UNTIL_PAST" => "valid_until",
        _ => return None,
    })
}

pub fn edit(tx: &Tx, id: &str, body: &EditEntry, key: &Key) -> Result<Changed> {
    scope(tx, MANAGE)?;
    let action = format!("edit:{id}");
    if let Some(answer) = replay(tx, key, &action, body)? {
        return Ok(answer);
    }
    let card = current(tx, id, body.expected_version)?;
    let version = card.content_version;
    let existing =
        body.entry_id.as_ref().map(|entry| store::entry(tx, id, entry, version)).transpose()?;
    let change = match body.action {
        EntryAction::Remove => {
            let entry = existing.ok_or_else(store::missing_entry)?;
            if entry.status != EntryStatus::Active {
                return Err(Error::conflict(
                    "PRIVATE_LIST_ENTRY_REMOVED",
                    "Esa entrada ya no está en la lista.",
                ));
            }
            EntryChange { previous: Some(entry), content: Err(body.reason.clone()) }
        }
        EntryAction::Upsert => {
            let content = written(tx, body)?;
            let same = store::by_key(tx, id, version, &content.key_sha256())?;
            if let Some(same) = same.as_ref().filter(|same| same.status == EntryStatus::Active)
                && existing.as_ref().is_none_or(|entry| entry.entry_id != same.entry_id)
            {
                return Err(duplicate(Some(&same.entry_id)));
            }
            let previous = existing.or(same);
            if previous.as_ref().and_then(|entry| entry.content.as_ref()) == Some(&content) {
                return Err(unchanged());
            }
            EntryChange { previous, content: Ok(content) }
        }
    };
    let entry = change.previous.as_ref().map_or("new", |entry| entry.entry_id.as_str()).to_owned();
    let changed = commit(tx, &card, &[change], (Source::Edit, None), &body.reason)?;
    let details = json!({
        "version": changed.list.content_version,
        "entry_action": body.action,
        "entry": entry,
    });
    let command = (key, "edit", request_hash(&action, body));
    finish(tx, command, "content_versioned", details, changed)
}
