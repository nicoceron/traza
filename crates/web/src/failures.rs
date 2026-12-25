//! Lets one slice remember that an answer failed, so people can ask for help about it.

use axum::response::Response;
use http::Method;

use crate::{App, Fault, Req, Viewer};

/// Something a signed-in person asked for and Traza could not answer. It never holds what they
/// typed: the address is the template of its route, such as `/cases/{case}`.
pub struct Failure<'a> {
    pub app: &'a App,
    pub viewer: &'a Viewer,
    pub trace: &'a str,
    pub method: &'a Method,
    pub route: &'a str,
    pub status: u16,
    pub code: &'a str,
}

/// Service that hears about every failure. It runs before the answer leaves and cannot change it.
pub struct Failures(pub Box<dyn Fn(&Failure<'_>) + Send + Sync>);

/// Reports an answer that failed because of Traza or of a source, not because of the person.
pub(crate) fn report(req: &Req, route: Option<&str>, response: &Response) {
    let (Some(viewer), Some(route)) = (&req.viewer, route) else { return };
    let Some(Fault(error)) = response.extensions().get::<Fault>() else { return };
    if !matches!(error.status(), 429 | 500 | 502 | 503 | 504) {
        return;
    }
    if let Some(Failures(hear)) = req.app.find() {
        hear(&Failure {
            app: &req.app,
            viewer,
            trace: &req.trace,
            method: &req.method,
            route,
            status: error.status(),
            code: error.code(),
        });
    }
}
