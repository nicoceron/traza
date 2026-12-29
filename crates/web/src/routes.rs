use std::collections::{BTreeMap, BTreeSet};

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
    /// Every address, with the query that its page is asked with for the copy of a workspace.
    /// `None` when it does not go in it.
    paths: BTreeMap<String, Option<String>>,
    /// The ones that programs of other sites may ask.
    anywhere: BTreeSet<String>,
}

/// Routes ready to be served.
pub(crate) struct Served {
    pub router: Router<Shared>,
    pub operations: Vec<Operation>,
    pub paths: BTreeMap<String, Option<String>>,
    pub anywhere: BTreeSet<String>,
}

/// Where the router looks for an operation. It only captures whole segments, so a verb at the end
/// is not part of it.
pub(crate) fn routed(path: &str) -> &str {
    path.rfind("}:").map_or(path, |end| &path[..=end])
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

    /// An API operation. `id` is its `operationId` in the published contract. A path that ends in
    /// a verb, such as `/v1/metrics/{id}:run`, gives its handler the segment with the verb.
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
        self.route(routed(path), route)
    }

    /// Something that programs of any site ask for, such as what an installation tells AI agents
    /// about itself. It never knows who is signed in to the browser that asks.
    #[must_use]
    pub fn anywhere(mut self, path: &str, route: MethodRouter<Shared>) -> Self {
        self.anywhere.insert(path.into());
        self.route(path, route)
    }

    /// Any other route: downloads, tiles, streams.
    #[must_use]
    pub fn route(mut self, path: &str, route: MethodRouter<Shared>) -> Self {
        self.router = self.router.route(path, route);
        self.paths.entry(path.into()).or_default();
        self
    }

    /// Names the pages that whoever leaves takes along, written as files. They read what the
    /// workspace keeps and never ask a public source. A page that shows only a part unless it is
    /// asked for everything brings that query, as in `/work/novedades?ver=equipo`.
    ///
    /// # Panics
    /// When there is no page at one of the addresses, which starting the program reveals.
    #[must_use]
    pub fn keeps(mut self, pages: &[&str]) -> Self {
        for page in pages {
            let (path, query) = page.split_once('?').unwrap_or((page, ""));
            let kept = self.paths.get_mut(path).unwrap_or_else(|| panic!("no page at {path}"));
            *kept = Some(query.into());
        }
        self
    }

    #[must_use]
    pub fn merge(mut self, other: Self) -> Self {
        self.router = self.router.merge(other.router);
        self.operations.extend(other.operations);
        self.anywhere.extend(other.anywhere);
        for (path, kept) in other.paths {
            let own = self.paths.entry(path).or_default();
            *own = own.take().or(kept);
        }
        self
    }

    pub(crate) fn served(self) -> Served {
        let Self { router, operations, paths, anywhere } = self;
        Served { router, operations, paths, anywhere }
    }
}
