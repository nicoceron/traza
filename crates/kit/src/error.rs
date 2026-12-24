use std::{borrow::Cow, fmt};

use serde::Serialize;
use serde_json::{Map, Value, json};

pub type Result<T, E = Error> = std::result::Result<T, E>;

/// Families of failure. Each one maps to a single HTTP status.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Invalid,
    Validation,
    Unauthorized,
    Forbidden,
    NotFound,
    Conflict,
    Policy,
    TooLarge,
    MediaType,
    RateLimited,
    Unavailable,
    Integrity,
    Internal,
}

impl Kind {
    pub const fn status(self) -> u16 {
        match self {
            Self::Invalid | Self::Integrity => 400,
            Self::Unauthorized => 401,
            Self::Forbidden => 403,
            Self::NotFound => 404,
            Self::Conflict => 409,
            Self::TooLarge => 413,
            Self::MediaType => 415,
            Self::Validation | Self::Policy => 422,
            Self::RateLimited => 429,
            Self::Internal => 500,
            Self::Unavailable => 503,
        }
    }

    const fn retryable(self) -> bool {
        matches!(self, Self::RateLimited | Self::Unavailable)
    }
}

/// A failure that is safe to show: stable code, plain message, no internals.
#[derive(Debug, Clone)]
pub struct Error(Box<Inner>);

#[derive(Debug, Clone)]
struct Inner {
    kind: Kind,
    code: Cow<'static, str>,
    message: Cow<'static, str>,
    field: Option<String>,
    details: Map<String, Value>,
}

macro_rules! constructors {
    ($($name:ident => $kind:ident),+ $(,)?) => {
        $(pub fn $name(code: impl Into<Cow<'static, str>>, message: impl Into<Cow<'static, str>>) -> Self {
            Self::new(Kind::$kind, code, message)
        })+
    };
}

impl Error {
    pub fn new(
        kind: Kind,
        code: impl Into<Cow<'static, str>>,
        message: impl Into<Cow<'static, str>>,
    ) -> Self {
        Self(Box::new(Inner {
            kind,
            code: code.into(),
            message: message.into(),
            field: None,
            details: Map::new(),
        }))
    }

    constructors! {
        invalid => Invalid,
        unauthorized => Unauthorized,
        forbidden => Forbidden,
        missing => NotFound,
        conflict => Conflict,
        policy => Policy,
        too_large => TooLarge,
        media_type => MediaType,
        rate_limited => RateLimited,
        unavailable => Unavailable,
        integrity => Integrity,
    }

    /// The request did not match its contract. The message comes from `messages/*.tsv`.
    pub fn validation(field: Option<String>, code: impl Into<Cow<'static, str>>) -> Self {
        let code = code.into();
        let message = explain(&code).unwrap_or("Revisa los datos y vuelve a intentarlo.");
        let mut error = Self::new(Kind::Validation, code, message);
        error.0.field = field;
        error
    }

    /// A field that did not parse, with the code of the type that refused it.
    pub fn refused(field: Option<String>, code: &'static str, reason: &str) -> Self {
        let mut error = Self::validation(field, code).with("reason", reason);
        if let Some(message) = explain(reason) {
            error.0.message = message.into();
        }
        error
    }

    /// An unexpected fault. The cause goes to the log, never to the person.
    pub fn internal(cause: impl fmt::Display) -> Self {
        let mut error =
            Self::new(Kind::Internal, "INTERNAL_ERROR", "No se pudo completar la solicitud.");
        error.0.details.insert("cause".into(), Value::String(cause.to_string()));
        error
    }

    #[must_use]
    pub fn with(mut self, key: &str, value: impl Into<Value>) -> Self {
        self.0.details.insert(key.into(), value.into());
        self
    }

    #[must_use]
    pub fn on(mut self, field: impl Into<String>) -> Self {
        self.0.field = Some(field.into());
        self
    }

    pub fn kind(&self) -> Kind {
        self.0.kind
    }
    pub fn code(&self) -> &str {
        &self.0.code
    }
    pub fn message(&self) -> &str {
        &self.0.message
    }
    pub fn field(&self) -> Option<&str> {
        self.0.field.as_deref()
    }
    pub fn status(&self) -> u16 {
        self.0.kind.status()
    }
    pub fn retryable(&self) -> bool {
        self.0.kind.retryable()
    }
    pub fn detail(&self, key: &str) -> Option<&Value> {
        self.0.details.get(key)
    }
    pub fn is(&self, code: &str) -> bool {
        self.0.code == code
    }

    /// Public error envelope. Internal causes are withheld.
    pub fn envelope(&self, trace: &str) -> Value {
        let details =
            if self.0.kind == Kind::Internal { Map::new() } else { self.0.details.clone() };
        json!({
            "contract_version": "1.0",
            "trace_id": trace,
            "error": {
                "code": self.0.code,
                "safe_message": self.0.message,
                "retryable": self.retryable(),
                "field": self.0.field,
                "details": details,
            }
        })
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.0.code, self.0.message)?;
        if let Some(cause) = self.0.details.get("cause").and_then(Value::as_str) {
            write!(f, " ({cause})")?;
        }
        Ok(())
    }
}

impl std::error::Error for Error {}

impl From<Rule> for Error {
    fn from(rule: Rule) -> Self {
        Self::validation(rule.field, rule.code)
    }
}

impl From<serde_json::Error> for Error {
    fn from(error: serde_json::Error) -> Self {
        Self::internal(error)
    }
}

impl From<std::io::Error> for Error {
    fn from(error: std::io::Error) -> Self {
        Self::internal(error)
    }
}

include!(concat!(env!("OUT_DIR"), "/messages.rs"));

/// What a rule code means, for people.
pub fn explain(code: &str) -> Option<&'static str> {
    MESSAGES.binary_search_by_key(&code, |(known, _)| known).ok().map(|index| MESSAGES[index].1)
}

/// A broken rule inside an otherwise well-formed value.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Rule {
    pub code: &'static str,
    pub field: Option<String>,
}

impl Rule {
    pub fn new(code: &'static str) -> Self {
        Self { code, field: None }
    }
    pub fn on(code: &'static str, field: impl Into<String>) -> Self {
        Self { code, field: Some(field.into()) }
    }
}
