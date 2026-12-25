//! What handlers receive. Everything here is already authenticated, bounded and checked.

use std::collections::HashMap;

pub use axum::Json;
use axum::{
    body::Bytes,
    extract::{FromRequest, FromRequestParts, Multipart, Request},
};
use http::{header, request::Parts};
use serde::de::DeserializeOwned;
use traza_db::{Actor, Tx};
use traza_kit::{Check, Error, Result};

use crate::{
    App, Fault, Req, Shared, Via, Viewer,
    welcome::{Open, visit},
};

/// A signed-in person or client, or a visitor on a page that is open to anyone.
#[derive(Clone)]
pub struct Caller {
    pub app: Shared,
    pub viewer: Viewer,
    pub actor: Actor,
}

impl Caller {
    pub fn read<T>(&self, work: impl FnOnce(&Tx) -> Result<T>) -> Result<T> {
        self.app.db.read(&self.actor, work)
    }

    pub fn write<T>(&self, work: impl FnOnce(&Tx) -> Result<T>) -> Result<T> {
        self.app.db.write(&self.actor, work)
    }

    pub fn can(&self, permission: &str) -> bool {
        self.viewer.can(permission)
    }

    /// Whether nobody has come in, so there is no workspace to read or write.
    pub fn visits(&self) -> bool {
        self.viewer.via == Via::Visitor
    }

    /// Fails unless the role grants `permission`. Repositories check again on their own.
    pub fn require(&self, permission: &str) -> Result<()> {
        if self.can(permission) {
            return Ok(());
        }
        Err(Error::forbidden("PERMISSION_DENIED", "Tu rol no permite esta acción.")
            .with("permission", permission))
    }
}

impl std::ops::Deref for Caller {
    type Target = App;
    fn deref(&self) -> &App {
        &self.app
    }
}

impl FromRequestParts<Shared> for Caller {
    type Rejection = Fault;

    async fn from_request_parts(
        parts: &mut Parts,
        app: &Shared,
    ) -> std::result::Result<Self, Fault> {
        let req = Req::current().ok_or_else(|| Error::internal("request context missing"))?;
        let viewer = match &req.viewer {
            Some(viewer) => viewer.clone(),
            None => visit(app, &req, parts.extensions.get::<Open>().is_some())?,
        };
        Ok(Self { app: app.clone(), actor: req.actor(), viewer })
    }
}

/// Idempotency key of an API command, taken from its header.
pub struct Key(pub traza_db::Key);

impl<S: Send + Sync> FromRequestParts<S> for Key {
    type Rejection = Fault;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> std::result::Result<Self, Fault> {
        let value = parts.headers.get("idempotency-key").and_then(|value| value.to_str().ok());
        Ok(Self(traza_db::Key::new(value.ok_or_else(traza_db::Key::required)?)?))
    }
}

/// JSON request body.
pub struct Body<T>(pub T);

impl<T: DeserializeOwned + Check, S: Send + Sync> FromRequest<S> for Body<T> {
    type Rejection = Fault;

    async fn from_request(request: Request, state: &S) -> std::result::Result<Self, Fault> {
        if media_type(request.headers()) != "application/json" {
            return Err(Error::media_type(
                "JSON_CONTENT_TYPE_REQUIRED",
                "La solicitud debe enviarse como JSON.",
            )
            .into());
        }
        let bytes = bytes(request, state).await?;
        let mut source = serde_json::Deserializer::from_slice(&bytes);
        let value: T = serde_path_to_error::deserialize(&mut source).map_err(|error| {
            let path = error.path().to_string();
            invalid(error.inner().to_string(), Some(path).filter(|path| path != "."))
        })?;
        source.end().map_err(|error| invalid(error.to_string(), None))?;
        value.check()?;
        Ok(Self(value))
    }
}

/// Query string. Types must reject unknown parameters.
pub struct Query<T>(pub T);

impl<T: DeserializeOwned + Check, S: Send + Sync> FromRequestParts<S> for Query<T> {
    type Rejection = Fault;

    async fn from_request_parts(parts: &mut Parts, _: &S) -> std::result::Result<Self, Fault> {
        let value: T = decode(parts.uri.query().unwrap_or_default().as_bytes())?;
        value.check()?;
        Ok(Self(value))
    }
}

/// HTML form: the key that makes the submission safe to repeat, and its fields.
pub struct Form<T>(pub traza_db::Key, pub T);

impl<T: DeserializeOwned + Check, S: Send + Sync> FromRequest<S> for Form<T> {
    type Rejection = Fault;

    async fn from_request(request: Request, state: &S) -> std::result::Result<Self, Fault> {
        if media_type(request.headers()) != "application/x-www-form-urlencoded" {
            return Err(
                Error::invalid("FORM_REQUIRED", "Envía el formulario desde la página.").into()
            );
        }
        let bytes = bytes(request, state).await?;
        let key = url::form_urlencoded::parse(&bytes)
            .find(|(name, _)| name == "_key")
            .and_then(|(_, value)| traza_db::Key::new(value).ok())
            .unwrap_or_else(traza_db::Key::random);
        let value: T = decode(&bytes)?;
        value.check()?;
        Ok(Self(key, value))
    }
}

/// Multipart form with files. Its route sets how many bytes it accepts.
pub struct Upload {
    pub key: traza_db::Key,
    pub fields: HashMap<String, Vec<String>>,
    pub files: Vec<UploadField>,
}

pub struct UploadField {
    pub name: String,
    pub file_name: String,
    pub media_type: String,
    pub bytes: Bytes,
}

impl Upload {
    pub fn text(&self, name: &str) -> Option<&str> {
        self.fields.get(name)?.first().map(String::as_str)
    }

    /// The text fields read as a typed form.
    pub fn form<T: DeserializeOwned + Check>(&self) -> Result<T> {
        let mut query = url::form_urlencoded::Serializer::new(String::new());
        for (name, values) in &self.fields {
            for value in values {
                query.append_pair(name, value);
            }
        }
        let value: T = decode(query.finish().as_bytes())?;
        value.check()?;
        Ok(value)
    }

    pub fn file(&self, name: &str) -> Result<&UploadField> {
        self.files
            .iter()
            .find(|file| file.name == name)
            .ok_or_else(|| Error::validation(Some(name.into()), "FILE_REQUIRED").on(name))
    }
}

impl<S: Send + Sync> FromRequest<S> for Upload {
    type Rejection = Fault;

    async fn from_request(request: Request, state: &S) -> std::result::Result<Self, Fault> {
        let refused = |error: axum::extract::multipart::MultipartError| {
            if error.status() == http::StatusCode::PAYLOAD_TOO_LARGE {
                too_large()
            } else {
                Error::invalid("MULTIPART_INVALID", "No se pudo leer el archivo enviado.")
            }
        };
        let header = request
            .headers()
            .get("idempotency-key")
            .and_then(|value| value.to_str().ok())
            .and_then(|value| traza_db::Key::new(value).ok());
        let mut form = Multipart::from_request(request, state).await.map_err(|_| {
            Error::invalid("MULTIPART_INVALID", "No se pudo leer el archivo enviado.")
        })?;
        let mut upload = Self {
            key: header.unwrap_or_else(traza_db::Key::random),
            fields: HashMap::new(),
            files: Vec::new(),
        };
        while let Some(field) = form.next_field().await.map_err(refused)? {
            let name = field.name().unwrap_or_default().to_owned();
            if let Some(file_name) = field.file_name().map(str::to_owned) {
                let media_type =
                    field.content_type().unwrap_or("application/octet-stream").to_owned();
                let bytes = field.bytes().await.map_err(refused)?;
                if !bytes.is_empty() {
                    upload.files.push(UploadField { name, file_name, media_type, bytes });
                }
            } else {
                let value = field.text().await.map_err(refused)?;
                if name == "_key" {
                    if let Ok(key) = traza_db::Key::new(value) {
                        upload.key = key;
                    }
                } else {
                    upload.fields.entry(name).or_default().push(value);
                }
            }
        }
        Ok(upload)
    }
}

/// Decodes fields after dropping the empty ones, which browsers always send. Names that end in
/// `[]` belong to repeated rows and keep their empty values, so the rows stay aligned.
fn decode<T: DeserializeOwned>(bytes: &[u8]) -> Result<T> {
    let mut filled = url::form_urlencoded::Serializer::new(String::new());
    for (name, value) in url::form_urlencoded::parse(bytes) {
        if (!value.trim().is_empty() || name.ends_with("[]")) && !name.starts_with('_') {
            filled.append_pair(&name, &value);
        }
    }
    let filled = filled.finish();
    let source = serde_html_form::Deserializer::new(url::form_urlencoded::parse(filled.as_bytes()));
    serde_path_to_error::deserialize(source).map_err(|error| {
        let path = error.path().to_string();
        invalid(error.inner().to_string(), Some(path).filter(|path| path != "."))
    })
}

/// Turns a parser message into a stable code, naming the field when it can.
fn invalid(message: String, path: Option<String>) -> Error {
    let quoted = message.split('`').nth(1).map(str::to_owned);
    let (code, field) = if message.starts_with("missing field") {
        ("FIELD_REQUIRED", join(path, quoted))
    } else if message.starts_with("unknown field") || message.starts_with("duplicate field") {
        ("PARAMETERS_INVALID", join(path, quoted))
    } else {
        ("REQUEST_VALIDATION_FAILED", path)
    };
    let reason = message.split(" at line").next().unwrap_or_default().to_owned();
    let own_code = !reason.is_empty()
        && reason.bytes().all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_');
    if own_code { Error::refused(field, code, &reason) } else { Error::validation(field, code) }
}

fn join(path: Option<String>, name: Option<String>) -> Option<String> {
    match (path, name) {
        (Some(path), Some(name)) if path != name && !path.ends_with(&format!(".{name}")) => {
            Some(format!("{path}.{name}"))
        }
        (path, name) => name.or(path),
    }
}

async fn bytes<S: Send + Sync>(request: Request, state: &S) -> Result<Bytes> {
    Bytes::from_request(request, state).await.map_err(|_| too_large())
}

fn too_large() -> Error {
    Error::too_large("REQUEST_TOO_LARGE", "El envío supera el tamaño permitido.")
}

fn media_type(headers: &http::HeaderMap) -> String {
    headers
        .get(header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .and_then(|value| value.split(';').next())
        .unwrap_or_default()
        .trim()
        .to_ascii_lowercase()
}
