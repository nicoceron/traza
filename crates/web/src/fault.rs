use axum::response::{IntoResponse, Response};
use http::StatusCode;
use traza_kit::{Error, Rule};

/// Handler failure. The boundary renders it as JSON for the API and as a page for people.
#[derive(Debug, Clone)]
pub struct Fault(pub Error);

/// Handler result.
pub type Out<T> = Result<T, Fault>;

impl From<Error> for Fault {
    fn from(error: Error) -> Self {
        Self(error)
    }
}

impl From<Rule> for Fault {
    fn from(rule: Rule) -> Self {
        Self(rule.into())
    }
}

impl From<serde_json::Error> for Fault {
    fn from(error: serde_json::Error) -> Self {
        Self(error.into())
    }
}

impl IntoResponse for Fault {
    fn into_response(self) -> Response {
        let status =
            StatusCode::from_u16(self.0.status()).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        let mut response = status.into_response();
        response.extensions_mut().insert(self);
        response
    }
}
