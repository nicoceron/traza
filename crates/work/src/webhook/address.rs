//! Where messages may go: a test inbox inside Traza, the addresses that the operator approved
//! and the ones each workspace adds.

use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
    sync::OnceLock,
};

use serde::Deserialize;
use serde_json::{Value, json};
use traza_db::{Tx, Vault};
use traza_kit::{At, Error, Result, text};
use traza_net::Outbound;
use traza_web::Config;
use url::Url;

use super::{event, rule, scope, subscription};

/// Key and address of the inbox that Traza keeps to try messages out. Nothing leaves for it.
pub const INBOX: &str = "traza";
const INBOX_URL: &str = "traza:buzon";

/// Addresses that a workspace may have at once.
const OWN: i64 = 20;
const LONGEST: usize = 2048;
/// Longest name of an address, with room for the number of a repeated one.
const NAME: usize = 60;

/// Limits of the file of the operator.
const FILE_BYTES: u64 = 65_536;
const ENTRIES: usize = 100;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Inbox,
    Operator,
    Own,
}

/// One address that a workspace can choose.
#[derive(Debug, Clone)]
pub struct Address {
    pub key: String,
    pub url: String,
    pub kind: Kind,
}

impl Address {
    /// What tells it from the others without its path, which often carries a password.
    pub fn host(&self) -> String {
        match self.kind {
            Kind::Inbox => INBOX.into(),
            _ => host(&self.url),
        }
    }
}

/// The server of an address, with its port when it is not the usual one.
pub fn host(url: &str) -> String {
    let Ok(url) = Url::parse(url) else { return String::new() };
    let host = url.host_str().unwrap_or_default();
    url.port().map_or_else(|| host.to_owned(), |port| format!("{host}:{port}"))
}

type Approved = BTreeMap<String, BTreeMap<String, String>>;

/// What sends the messages.
pub struct Courier {
    pub(super) out: Outbound,
    approved: Approved,
    vault: OnceLock<Vault>,
    vault_file: PathBuf,
}

fn setting(name: &str) -> Option<PathBuf> {
    [format!("TRAZA_{name}"), format!("CPDI_WEBHOOK_{name}")]
        .iter()
        .filter_map(std::env::var_os)
        .find(|value| !value.is_empty())
        .map(PathBuf::from)
}

impl Courier {
    /// Reads the addresses of the operator, if they wrote any.
    pub fn new(cfg: &Config) -> Result<Self> {
        let out = Outbound::new(cfg.local())?;
        let approved = match setting("ENDPOINTS_FILE") {
            Some(file) => approved(&file, &out)?,
            None => Approved::new(),
        };
        let vault_file = setting("VAULT_KEY_FILE").unwrap_or_else(|| cfg.data.join(Vault::FILE));
        Ok(Self { out, approved, vault: OnceLock::new(), vault_file })
    }

    /// The key that seals the secrets. It is made the first time that somebody needs one.
    pub(super) fn vault(&self) -> Result<&Vault> {
        if let Some(vault) = self.vault.get() {
            return Ok(vault);
        }
        let opened = Vault::open(&self.vault_file)?;
        Ok(self.vault.get_or_init(|| opened))
    }

    /// Every address that the workspace can choose today, by name.
    pub fn addresses(&self, tx: &Tx) -> Result<Vec<Address>> {
        let tenant = tx.tenant()?;
        let mut all = vec![Address { key: INBOX.into(), url: INBOX_URL.into(), kind: Kind::Inbox }];
        let approved = self.approved.get(tenant).into_iter().flatten();
        all.extend(approved.map(|(key, url)| Address {
            key: key.clone(),
            url: url.clone(),
            kind: Kind::Operator,
        }));
        let own = tx.all(
            "SELECT endpoint_key, url FROM webhook_address
             WHERE tenant_id = ? AND removed_at IS NULL",
            [tenant],
            |row| Ok(Address { key: row.get(0)?, url: row.get(1)?, kind: Kind::Own }),
        )?;
        all.extend(own);
        all.sort_by(|a, b| a.key.cmp(&b.key));
        Ok(all)
    }

    pub fn address(&self, tx: &Tx, key: &str) -> Result<Address> {
        let found = self.addresses(tx)?.into_iter().find(|address| address.key == key);
        found.ok_or_else(|| {
            Error::invalid(
                "WEBHOOK_ENDPOINT_NOT_APPROVED",
                "Esa dirección no está entre las que este espacio puede usar.",
            )
        })
    }

    /// Adds an address of the workspace and answers its name.
    pub fn add(&self, tx: &Tx, written: &str) -> Result<String> {
        let tenant = scope(tx)?;
        let url = self.out.check(written.trim())?;
        if url.as_str().len() > LONGEST {
            return Err(Error::invalid("WEBHOOK_URL_INVALID", "La dirección es demasiado larga."));
        }
        let all = self.addresses(tx)?;
        if let Some(same) = all.iter().find(|address| address.url == url.as_str()) {
            return Ok(same.key.clone());
        }
        if all.iter().filter(|address| address.kind == Kind::Own).count() as i64 >= OWN {
            return Err(Error::invalid(
                "WEBHOOK_ADDRESS_LIMIT",
                "Este espacio ya tiene 20 direcciones. Quita una que no uses.",
            ));
        }
        let name = text::words(url.host_str().unwrap_or_default()).join("-");
        let name: String = name.chars().take(NAME).collect();
        let used = |key: &str| {
            tx.exists(
                "SELECT 1 FROM webhook_address WHERE tenant_id = ? AND endpoint_key = ?",
                (tenant, key),
            )
        };
        let mut key = name.clone();
        let mut number = 1;
        // A name is never used again, so an old message always says where it went.
        while key.is_empty() || all.iter().any(|address| address.key == key) || used(&key)? {
            number += 1;
            key = format!("{name}-{number}").trim_start_matches('-').to_owned();
        }
        tx.run(
            "INSERT INTO webhook_address VALUES (?, ?, ?, ?, ?, NULL)",
            (tenant, &key, url.as_str(), tx.principal_id()?, tx.now()),
        )?;
        tx.audit(event("webhook_address_added", &key).meta("host", url.host_str()))?;
        Ok(key)
    }

    /// Takes an address of the workspace away and ends every notice that goes to it.
    pub fn remove(&self, tx: &Tx, key: &str) -> Result<()> {
        let tenant = scope(tx)?;
        tx.run_one(
            "UPDATE webhook_address SET removed_at = ?
             WHERE tenant_id = ? AND endpoint_key = ? AND removed_at IS NULL",
            (tx.now(), tenant, key),
            super::missing,
        )?;
        rule::end_to(tx, key)?;
        subscription::end_to(tx, key)?;
        tx.audit(event("webhook_address_removed", key))?;
        Ok(())
    }

    /// Seals a secret together with where it belongs, so that it opens nowhere else.
    pub(super) fn seal(&self, tenant: &str, url: &str, secret: &str) -> Result<String> {
        let body = json!({
            "tenant_id": tenant, "endpoint_url": url, "secret": secret, "channel": Value::Null
        });
        self.vault()?.seal(&body.to_string())
    }

    /// The secret of a message that goes to `url`.
    pub(super) fn unseal(&self, tenant: &str, url: &str, sealed: &str) -> Result<String> {
        #[derive(Deserialize)]
        struct Sealed {
            tenant_id: String,
            endpoint_url: String,
            secret: String,
        }
        let sealed: Sealed = serde_json::from_str(&self.vault()?.unseal(sealed)?)?;
        if sealed.tenant_id != tenant || sealed.endpoint_url != url {
            return Err(Error::integrity(
                "WEBHOOK_SECRET_SCOPE",
                "El secreto guardado pertenece a otra dirección.",
            ));
        }
        Ok(sealed.secret)
    }
}

/// Reads the file with the addresses that the operator approved for each workspace.
fn approved(file: &Path, out: &Outbound) -> Result<Approved> {
    #[derive(Deserialize)]
    #[serde(deny_unknown_fields)]
    struct Written {
        version: u32,
        tenants: Approved,
    }
    let wrong = || {
        Error::invalid(
            "WEBHOOK_ALLOWLIST_INVALID",
            "El archivo de direcciones aprobadas para los avisos no se puede leer.",
        )
    };
    if std::fs::metadata(file).map_err(|_| wrong())?.len() > FILE_BYTES {
        return Err(wrong());
    }
    let text = std::fs::read(file).map_err(|_| wrong())?;
    let written: Written = serde_json::from_slice(&text).map_err(|_| wrong())?;
    let sound = |addresses: &BTreeMap<String, String>| {
        addresses.len() <= ENTRIES
            && addresses
                .iter()
                .all(|(key, url)| named(key) && key != INBOX && out.check(url).is_ok())
    };
    if written.version != 1
        || written.tenants.len() > ENTRIES
        || !written.tenants.values().all(sound)
    {
        return Err(wrong());
    }
    Ok(written.tenants)
}

/// Whether a text can be the name of an address.
pub fn named(key: &str) -> bool {
    (1..=64).contains(&key.len())
        && key.bytes().all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-'))
}

/// When an address of the workspace was added and by whom.
#[derive(Debug, Clone)]
pub struct Added {
    pub by: String,
    pub at: At,
}

pub fn added(tx: &Tx, key: &str) -> Result<Option<Added>> {
    tx.one(
        "SELECT created_by, created_at FROM webhook_address
         WHERE tenant_id = ? AND endpoint_key = ? AND removed_at IS NULL",
        (tx.tenant()?, key),
        |row| Ok(Added { by: row.get(0)?, at: row.get(1)? }),
    )
}
