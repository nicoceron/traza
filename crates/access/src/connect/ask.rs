//! What a program asks a person for, until they answer.

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use traza_db::{Pepper, Tx};
use traza_kit::{Error, Result, canonical, sha256};
use traza_web::App;
use url::Url;

use super::{
    client::{self, Client},
    room,
};
use crate::{plan, session};

/// Minutes that a person has to answer, which may include opening an account.
const ANSWER: i64 = 60;
/// Minutes that a program has to come for its keys.
const CODE: i64 = 10;

/// Page where a person answers.
pub(crate) const CONSENT: &str = "/conectar";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub(crate) struct Asked {
    /// Where the answer goes.
    pub back: Url,
    /// The raw `redirect_uri` sent at `/oauth/authorize`, or `None` if omitted.
    #[serde(default)]
    pub sent_redirect: Option<String>,
    state: Option<String>,
    challenge: String,
    /// Whether it wants to save things, and not only to read.
    pub writes: bool,
}

/// What a program sent, as it wrote it.
pub(super) struct Sent {
    pub back: Url,
    pub sent_redirect: Option<String>,
    pub state: Option<String>,
    pub challenge: Option<String>,
    pub method: Option<String>,
    pub scope: Option<String>,
}

impl Asked {
    /// `None` when the program does not prove, in the way that this server knows, that whoever
    /// comes for the keys is the same that asked.
    pub fn read(sent: Sent) -> Option<Self> {
        let challenge = sent.challenge.filter(|text| {
            URL_SAFE_NO_PAD.decode(text).is_ok_and(|digest| digest.len() == 32)
                && sent.method.as_deref() == Some("S256")
        })?;
        let scopes = sent.scope.unwrap_or_default();
        let wants = |scope: &str| scopes.split_whitespace().any(|one| one == scope);
        // Without a known scope it gets the usual ones, which include saving.
        let writes = wants("write") || !wants("read");
        Some(Self {
            back: sent.back,
            sent_redirect: sent.sent_redirect,
            state: sent.state,
            challenge,
            writes,
        })
    }

    /// The address of the answer, with what it says.
    pub fn answer(&self, app: &App, said: &[(&str, &str)]) -> Url {
        answer(app, &self.back, self.state.as_deref(), said)
    }

    /// Whether whoever comes for the keys knows what the program made up when it asked.
    pub fn proven(challenge: &str, verifier: &str) -> bool {
        use sha2::{Digest, Sha256};
        use subtle::ConstantTimeEq;
        let digest = URL_SAFE_NO_PAD.encode(Sha256::digest(verifier));
        digest.as_bytes().ct_eq(challenge.as_bytes()).into()
    }
}

pub(super) fn answer(app: &App, back: &Url, state: Option<&str>, said: &[(&str, &str)]) -> Url {
    let mut address = back.clone();
    {
        let mut query = address.query_pairs_mut();
        query.extend_pairs(said);
        if let Some(state) = state {
            query.append_pair("state", state);
        }
        // So a program that talks to several servers knows which one answered.
        query.append_pair("iss", &app.cfg.link(""));
    }
    address
}

/// Keeps what a program asked for and returns what the page of the person needs to find it.
pub(super) fn begin(tx: &Tx, client: &Client, asked: &Asked) -> Result<String> {
    let token = Pepper::token();
    let until = tx.now() + TimeDelta::minutes(ANSWER);
    tx.run(
        "INSERT INTO oauth_request VALUES (?, ?, ?, ?)",
        (sha256(&token), &client.id, canonical(asked), until),
    )?;
    tx.run("UPDATE oauth_client SET used_at = ? WHERE client_id = ?", (tx.now(), &client.id))?;
    Ok(token)
}

fn gone() -> Error {
    Error::missing(
        "CONNECTION_REQUEST_ENDED",
        "Esta solicitud venció o ya la respondiste. Vuelve a conectar desde el programa.",
    )
}

/// Who asks and for what, while nobody has answered.
pub(crate) fn pending(tx: &Tx, token: &str) -> Result<(Client, Asked)> {
    let sql = "SELECT client_id, asked_json FROM oauth_request
               WHERE request_hash = ? AND expires_at > ?";
    let found = tx.one(sql, (sha256(token), tx.now()), |row| {
        Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
    })?;
    let (client, asked) = found.ok_or_else(gone)?;
    let client = client::known(tx, &client)?.ok_or_else(gone)?;
    Ok((client, serde_json::from_str(&asked).map_err(Error::internal)?))
}

/// The program that waits for whoever is at the door, by the page they want to open.
pub(crate) fn named(tx: &Tx, back: &str) -> Option<String> {
    let token = back.strip_prefix(CONSENT)?.strip_prefix("?solicitud=")?;
    pending(tx, token).ok().map(|(client, _)| client.name)
}

fn take(tx: &Tx, token: &str) -> Result<(Client, Asked)> {
    let found = pending(tx, token)?;
    tx.run("DELETE FROM oauth_request WHERE request_hash = ?", [sha256(token)])?;
    Ok(found)
}

/// Connects a program to whoever acts in `tx`, and returns the address where it hears about it.
pub(crate) fn allow(app: &App, tx: &Tx, token: &str, writes: bool) -> Result<(Client, Url)> {
    plan::assistant(tx)?;
    room(tx)?;
    let (client, asked) = take(tx, token)?;
    let id = tx.id("connection");
    let (tenant, person, now) = (tx.tenant()?, tx.principal_id()?, tx.now());
    let writes = writes && asked.writes;
    tx.run(
        "INSERT INTO connection VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
        (&id, tenant, person, &client.id, &client.name, writes, now),
    )?;
    let code = Pepper::token();
    let until = now + TimeDelta::minutes(CODE);
    tx.run(
        "INSERT INTO connection_code VALUES (?, ?, ?, ?, ?, NULL)",
        (sha256(&code), &id, &asked.challenge, asked.sent_redirect.as_deref().unwrap_or(""), until),
    )?;
    tx.audit(
        session::event("program_connected", person)
            .meta("program", &client.name)
            .meta("writes", writes),
    )?;
    let address = asked.answer(app, &[("code", &code)]);
    Ok((client, address))
}

/// Says no, and returns the address where the program hears about it.
pub(crate) fn refuse(app: &App, tx: &Tx, token: &str) -> Result<(Client, Url)> {
    let (client, asked) = take(tx, token)?;
    let said = [("error", "access_denied"), ("error_description", "The person said no.")];
    let address = asked.answer(app, &said);
    Ok((client, address))
}
