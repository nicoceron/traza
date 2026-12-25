use axum::{
    Extension, Router,
    handler::Handler,
    routing::{MethodRouter, delete, get, patch, post, put},
};
use http::Method;
use serde::Serialize;

use crate::{Shared, welcome::Open};

/// One operation of the public API.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize)]
pub struct Operation {
    pub method: String,
    pub path: String,
    pub id: &'static str,
}

/// Routes of one slice. API operations are recorded so the published contract and the code
/// can be compared.
#[derive(Default)]
pub struct Routes {
    router: Router<Shared>,
    operations: Vec<Operation>,
}

impl Routes {
    pub fn new() -> Self {
        Self::default()
    }

    /// A page for people.
    #[must_use]
    pub fn page<H: Handler<T, Shared>, T: 'static>(self, path: &str, handler: H) -> Self {
        self.route(path, get(handler))
    }

    /// A page that anyone may read, also without an account, where the installation welcomes
    /// visitors. In the others it is like any [`page`](Self::page).
    #[must_use]
    pub fn open<H: Handler<T, Shared>, T: 'static>(self, path: &str, handler: H) -> Self {
        self.route(path, get(handler).layer(Extension(Open)))
    }

    /// The destination of an HTML form. It answers with a redirect.
    #[must_use]
    pub fn form<H: Handler<T, Shared>, T: 'static>(self, path: &str, handler: H) -> Self {
        self.route(path, post(handler))
    }

    /// An API operation. `id` is its `operationId` in the published contract. The router only
    /// captures whole segments, so a path that ends in a verb, such as `/v1/metrics/{id}:run`,
    /// gives its handler the segment with the verb.
    #[must_use]
    pub fn api<H: Handler<T, Shared>, T: 'static>(
        mut self,
        method: Method,
        path: &str,
        id: &'static str,
        handler: H,
    ) -> Self {
        self.operations.push(Operation { method: method.to_string(), path: path.into(), id });
        let route = match method {
            Method::GET => get(handler),
            Method::POST => post(handler),
            Method::PUT => put(handler),
            Method::PATCH => patch(handler),
            Method::DELETE => delete(handler),
            other => panic!("unsupported method {other}"),
        };
        self.route(path.rfind("}:").map_or(path, |end| &path[..=end]), route)
    }

    /// Any other route: downloads, tiles, streams.
    #[must_use]
    pub fn route(mut self, path: &str, route: MethodRouter<Shared>) -> Self {
        self.router = self.router.route(path, route);
        self
    }

    #[must_use]
    pub fn merge(mut self, other: Self) -> Self {
        self.router = self.router.merge(other.router);
        self.operations.extend(other.operations);
        self
    }

    pub fn into_parts(self) -> (Router<Shared>, Vec<Operation>) {
        (self.router, self.operations)
    }
}
