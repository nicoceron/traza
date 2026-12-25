//! Sign-in with an outside provider, with OpenID Connect: authorization code, PKCE, state and
//! nonce. What the provider answers is believed only after checking its signature, its issuer,
//! who it was written for, its term and that it answers this very attempt.

use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use aws_lc_rs::signature::{RSA_PKCS1_2048_8192_SHA256, RsaPublicKeyComponents};
use base64::{
    Engine,
    engine::general_purpose::{STANDARD, URL_SAFE_NO_PAD},
};
use http::{Method, header};
use serde::Deserialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
use tokio::sync::Mutex;
use traza_kit::{At, Error, Result, Str};
use traza_net::{Content, Partner};
use url::Url;

use crate::{members::Identity, settings::SignIn};

/// Clocks of two honest servers can differ by this much.
const LEEWAY: i64 = 60;
/// How long the provider's documents are kept before reading them again.
const FRESH: Duration = Duration::from_secs(3600);
/// A key that nobody published makes the documents be read again, but not more often than this.
const RETRY: Duration = Duration::from_secs(10);

pub struct Provider {
    cfg: SignIn,
    address: Url,
    partner: Partner,
    documents: Mutex<Option<Documents>>,
}

#[derive(Clone)]
struct Documents {
    endpoints: Arc<Endpoints>,
    keys: Arc<Vec<PublicKey>>,
    read: Instant,
}

/// What the provider publishes about itself.
#[derive(Deserialize)]
struct Metadata {
    issuer: String,
    authorization_endpoint: String,
    token_endpoint: String,
    jwks_uri: String,
    #[serde(default)]
    authorization_response_iss_parameter_supported: bool,
    #[serde(default)]
    token_endpoint_auth_methods_supported: Vec<String>,
}

struct Endpoints {
    authorization: Url,
    token: Url,
    keys: Url,
    /// The provider promised to name itself when it sends the person back.
    names_itself: bool,
    /// The secret travels in the form because the provider does not accept it in the header.
    secret_in_form: bool,
}

#[derive(Deserialize)]
struct KeySet {
    keys: Vec<Value>,
}

#[derive(Deserialize)]
struct PublicKey {
    kty: String,
    kid: Option<String>,
    #[serde(rename = "use")]
    usage: Option<String>,
    alg: Option<String>,
    n: String,
    e: String,
}

#[derive(Deserialize)]
struct Head {
    alg: String,
    kid: Option<String>,
    crit: Option<Value>,
}

#[derive(Deserialize)]
struct Claims {
    iss: String,
    sub: String,
    aud: Value,
    azp: Option<String>,
    exp: i64,
    iat: i64,
    nbf: Option<i64>,
    nonce: Option<String>,
    email: Option<String>,
    email_verified: Option<Value>,
    /// Organization that manages the account, when it is a Google one.
    hd: Option<String>,
    name: Option<String>,
}

impl Claims {
    /// Google answers for the mailboxes that it hosts. For the rest, a confirmed address only
    /// says that somebody read it once.
    fn hosts(&self, email: &str) -> bool {
        let own = email.ends_with("@gmail.com") || email.ends_with("@googlemail.com");
        self.iss == "https://accounts.google.com" && (own || self.hd.is_some())
    }
}

#[derive(Deserialize)]
struct Tokens {
    id_token: String,
}

/// What came back with the person from the provider.
pub(crate) struct Return<'a> {
    pub code: &'a str,
    pub issuer: Option<&'a str>,
}

/// A value for one use, derived from the secret that only this browser has. It says nothing
/// about the secret or about the other values.
fn derive(purpose: &str, secret: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(format!("{purpose}:{secret}")))
}

/// Whether the provider answered the attempt that this browser started.
pub(crate) fn same_attempt(secret: &str, state: &str) -> bool {
    derive("state", secret).as_bytes().ct_eq(state.as_bytes()).into()
}

fn refused(reason: &'static str) -> Error {
    tracing::warn!(reason, "sign-in answer refused");
    Error::unauthorized("OIDC_IDENTITY_INVALID", "No se pudo confirmar quién eres.")
}

fn silent() -> Error {
    Error::unavailable(
        "OIDC_UNAVAILABLE",
        "El proveedor de inicio de sesión no respondió. Intenta en unos minutos.",
    )
}

impl Provider {
    pub fn new(cfg: SignIn) -> Result<Self> {
        let address = Url::parse(&cfg.issuer).map_err(Error::internal)?;
        let partner = Partner::new(Duration::from_secs(10))?;
        Ok(Self { cfg, address, partner, documents: Mutex::new(None) })
    }

    /// What people call the provider.
    pub fn name(&self) -> &str {
        &self.cfg.name
    }

    /// The site where people prove who they are, as far as it is known.
    pub(crate) fn site(&self) -> Url {
        let kept = self.documents.try_lock().ok();
        let known = kept.and_then(|kept| Some(kept.as_ref()?.endpoints.authorization.clone()));
        known.unwrap_or_else(|| self.address.clone())
    }

    /// Where the person continues. It fails before anything is saved when the provider's own
    /// documents cannot be trusted.
    pub(crate) async fn departure(&self, secret: &str, back: &str) -> Result<Url> {
        let documents = self.documents(None).await?;
        let mut address = documents.endpoints.authorization.clone();
        address
            .query_pairs_mut()
            .append_pair("response_type", "code")
            .append_pair("client_id", &self.cfg.client_id)
            .append_pair("redirect_uri", back)
            .append_pair("scope", "openid email profile")
            .append_pair("state", &derive("state", secret))
            .append_pair("nonce", &derive("nonce", secret))
            .append_pair("code_challenge", &challenge(secret))
            .append_pair("code_challenge_method", "S256")
            .append_pair("prompt", "select_account");
        Ok(address)
    }

    /// Exchanges the code for a signed statement and checks all of it.
    pub(crate) async fn confirm(
        &self,
        secret: &str,
        back: &str,
        answer: Return<'_>,
    ) -> Result<Identity> {
        let documents = self.documents(None).await?;
        match answer.issuer {
            Some(issuer) if issuer != self.cfg.issuer => return Err(refused("another issuer")),
            None if documents.endpoints.names_itself => return Err(refused("issuer missing")),
            _ => {}
        }
        let token = self.exchange(&documents.endpoints, secret, back, answer.code).await?;
        let (head, signed, signature) = parts(&token)?;
        let documents = match documents.key(&head) {
            Some(_) => documents,
            // The provider changes its keys from time to time.
            None => self.documents(Some(documents.read)).await?,
        };
        let key = documents.key(&head).ok_or_else(|| refused("unknown key"))?;
        key.verify(signed, &signature)?;
        self.believe(claims(signed)?, &derive("nonce", secret))
    }

    async fn exchange(
        &self,
        endpoints: &Endpoints,
        secret: &str,
        back: &str,
        code: &str,
    ) -> Result<String> {
        let verifier = derive("verifier", secret);
        let password = self.cfg.client_secret.expose();
        let mut form = vec![
            ("grant_type", "authorization_code"),
            ("code", code),
            ("redirect_uri", back),
            ("code_verifier", &verifier),
        ];
        let encode = |text: &str| -> String {
            url::form_urlencoded::byte_serialize(text.as_bytes()).collect()
        };
        let pair = format!("{}:{}", encode(&self.cfg.client_id), encode(password));
        let basic = format!("Basic {}", STANDARD.encode(pair));
        let mut headers = vec![(header::AUTHORIZATION, basic.as_str())];
        if endpoints.secret_in_form {
            headers.clear();
            form.push(("client_id", &self.cfg.client_id));
            form.push(("client_secret", password));
        }
        let answer = self
            .partner
            .send(Method::POST, &endpoints.token, &headers, Content::Form(&form))
            .await?;
        if answer.status >= 500 {
            return Err(silent());
        }
        if answer.status != 200 {
            return Err(refused("code not accepted"));
        }
        let tokens: Tokens = answer.json().map_err(|_| refused("no signed statement"))?;
        Ok(tokens.id_token)
    }

    /// The rules of the standard for a statement received this way, applied to the letter.
    fn believe(&self, claims: Claims, nonce: &str) -> Result<Identity> {
        let now = At::now().timestamp();
        if claims.iss != self.cfg.issuer {
            return Err(refused("written by another issuer"));
        }
        let audience = match &claims.aud {
            Value::Array(all) if all.len() == 1 => all[0].as_str(),
            other => other.as_str(),
        };
        let other_party = claims.azp.as_ref().is_some_and(|party| *party != self.cfg.client_id);
        if audience != Some(self.cfg.client_id.as_str()) || other_party {
            return Err(refused("written for another application"));
        }
        if claims.exp.saturating_add(LEEWAY) <= now
            || claims.iat > now + LEEWAY
            || claims.nbf.is_some_and(|start| start > now + LEEWAY)
        {
            return Err(refused("outside its term"));
        }
        let sent = claims.nonce.as_deref().unwrap_or_default();
        if !bool::from(sent.as_bytes().ct_eq(nonce.as_bytes())) {
            return Err(refused("answer to another attempt"));
        }
        if claims.sub.is_empty() || claims.sub.len() > 255 {
            return Err(refused("no subject"));
        }
        let confirmed = claims.email_verified == Some(Value::Bool(true));
        let email = claims.email.as_deref().filter(|_| confirmed);
        let email = email.and_then(|email| crate::members::Email::new(email).ok());
        let email = email.ok_or_else(|| {
            Error::unauthorized("OIDC_EMAIL_UNVERIFIED", "Tu correo no está confirmado.")
        })?;
        let mailbox = claims.hosts(email.as_str());
        let name = claims.name.map(Str::<1, 120>::clip).filter(|name| !name.is_empty());
        Ok(Identity {
            issuer: claims.iss,
            subject: claims.sub,
            email: email.to_string(),
            name: name.map(Str::into_string),
            mailbox,
        })
    }

    /// The provider's documents, read again when they are old or, with `stale`, when a key is
    /// missing from the ones read at that moment.
    async fn documents(&self, stale: Option<Instant>) -> Result<Documents> {
        let mut kept = self.documents.lock().await;
        if let Some(documents) = kept.as_ref() {
            let age = documents.read.elapsed();
            let enough = match stale {
                Some(read) => documents.read > read || age < RETRY,
                None => age < FRESH,
            };
            if enough {
                return Ok(documents.clone());
            }
        }
        let fresh = self.read().await?;
        *kept = Some(fresh.clone());
        Ok(fresh)
    }

    async fn read(&self) -> Result<Documents> {
        let base = self.cfg.issuer.trim_end_matches('/');
        let place = Url::parse(&format!("{base}/.well-known/openid-configuration"))
            .map_err(Error::internal)?;
        let metadata: Metadata = self.document(&place).await?;
        let endpoints = self.endpoints(metadata)?;
        let set: KeySet = self.document(&endpoints.keys).await?;
        // A set may hold keys of kinds that Traza does not use.
        let keys = set.keys.into_iter().filter_map(|key| serde_json::from_value(key).ok());
        Ok(Documents {
            endpoints: Arc::new(endpoints),
            keys: Arc::new(keys.collect()),
            read: Instant::now(),
        })
    }

    async fn document<T: serde::de::DeserializeOwned>(&self, place: &Url) -> Result<T> {
        let answer = self.partner.send(Method::GET, place, &[], Content::Empty).await?;
        if answer.status != 200 {
            return Err(silent());
        }
        answer.json()
    }

    fn endpoints(&self, metadata: Metadata) -> Result<Endpoints> {
        if metadata.issuer != self.cfg.issuer {
            return Err(Error::unavailable(
                "OIDC_ISSUER_INVALID",
                "El proveedor de inicio de sesión no es el que se configuró.",
            ));
        }
        let endpoint = |text: &str| {
            // The parser forgives spaces and line breaks that no real address has.
            let clean = !text.chars().any(|c| c.is_whitespace() || c.is_control());
            Url::parse(text)
                .ok()
                .filter(|url| clean && Partner::accepts(url))
                // Only a stand-in on this computer may send people to this computer.
                .filter(|url| url.scheme() == "https" || Partner::is_loopback(&self.address))
                .ok_or_else(|| {
                    Error::unavailable(
                        "OIDC_ENDPOINT_INVALID",
                        "El proveedor de inicio de sesión publicó una dirección que no es segura.",
                    )
                })
        };
        let methods = &metadata.token_endpoint_auth_methods_supported;
        let accepts = |method: &str| methods.iter().any(|one| one == method);
        Ok(Endpoints {
            authorization: endpoint(&metadata.authorization_endpoint)?,
            token: endpoint(&metadata.token_endpoint)?,
            keys: endpoint(&metadata.jwks_uri)?,
            names_itself: metadata.authorization_response_iss_parameter_supported,
            secret_in_form: accepts("client_secret_post") && !accepts("client_secret_basic"),
        })
    }
}

fn challenge(secret: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(derive("verifier", secret)))
}

/// Splits a statement into its header, the text that was signed and the signature. Only one
/// algorithm is accepted, so a statement cannot choose an easier one.
fn parts(token: &str) -> Result<(Head, &str, Vec<u8>)> {
    if token.len() > 16_384 {
        return Err(refused("statement too long"));
    }
    let (signed, signature) = token.rsplit_once('.').ok_or_else(|| refused("not a statement"))?;
    let (head, body) = signed.split_once('.').ok_or_else(|| refused("not a statement"))?;
    if body.contains('.') {
        return Err(refused("not a signed statement"));
    }
    let head: Head = decode(head)?;
    if head.alg != "RS256" || head.crit.is_some() {
        return Err(refused("algorithm not accepted"));
    }
    let signature = URL_SAFE_NO_PAD.decode(signature).map_err(|_| refused("signature damaged"))?;
    Ok((head, signed, signature))
}

fn claims(signed: &str) -> Result<Claims> {
    decode(signed.split_once('.').map_or("", |(_, body)| body))
}

fn decode<T: serde::de::DeserializeOwned>(text: &str) -> Result<T> {
    let bytes = URL_SAFE_NO_PAD.decode(text).map_err(|_| refused("statement damaged"))?;
    serde_json::from_slice(&bytes).map_err(|_| refused("statement damaged"))
}

impl Documents {
    /// The published key that a statement names. Without a name there must be only one.
    fn key(&self, head: &Head) -> Option<&PublicKey> {
        let mut fit = self.keys.iter().filter(|key| {
            key.kty == "RSA"
                && key.usage.as_deref().is_none_or(|usage| usage == "sig")
                && key.alg.as_deref().is_none_or(|alg| alg == "RS256")
                && (head.kid.is_none() || key.kid == head.kid)
        });
        let first = fit.next()?;
        fit.next().is_none().then_some(first)
    }
}

impl PublicKey {
    fn verify(&self, signed: &str, signature: &[u8]) -> Result<()> {
        let number = |text: &str| -> Option<Vec<u8>> {
            let bytes = URL_SAFE_NO_PAD.decode(text).ok()?;
            let start = bytes.iter().position(|byte| *byte != 0)?;
            Some(bytes[start..].to_vec())
        };
        let (Some(n), Some(e)) = (number(&self.n), number(&self.e)) else {
            return Err(refused("key damaged"));
        };
        RsaPublicKeyComponents { n, e }
            .verify(&RSA_PKCS1_2048_8192_SHA256, signed.as_bytes(), signature)
            .map_err(|_| refused("signature does not match"))
    }
}
