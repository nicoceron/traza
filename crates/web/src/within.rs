//! Traza answering itself, without a connection: the pages of a copy that somebody takes along,
//! and the operations of the API that an AI agent asks for.

use std::{collections::BTreeMap, panic::AssertUnwindSafe, sync::Arc};

use axum::{Router, body::Body, response::Response};
use futures::FutureExt;
use http::{Method, Request};
use parking_lot::RwLock;
use tower::ServiceExt;
use traza_kit::{Error, Result};

use crate::{App, Fault, Operation, Page, Req, Shared, Viewer, routes::routed};

/// What the running server answers. It reaches the application and the application reaches it,
/// so the server clears it when it stops.
#[derive(Default)]
pub(crate) struct Within(RwLock<Option<Arc<Served>>>);

struct Served {
    router: Router,
    /// The query that each page of the copy of a workspace is asked with. `None` for the others.
    kept: matchit::Router<Option<String>>,
    operations: Vec<Operation>,
}

impl Within {
    pub(crate) fn open(
        &self,
        router: Router,
        paths: BTreeMap<String, Option<String>>,
        operations: Vec<Operation>,
    ) -> Result<()> {
        let mut kept = matchit::Router::new();
        for (path, query) in paths {
            kept.insert(path, query).map_err(Error::internal)?;
        }
        *self.0.write() = Some(Arc::new(Served { router, kept, operations }));
        Ok(())
    }

    /// The operation of the API behind a route.
    pub(crate) fn operation(&self, method: &Method, route: &str) -> Option<&'static str> {
        let served = self.0.read().clone()?;
        let same = |one: &&Operation| one.method == method.as_str() && routed(&one.path) == route;
        served.operations.iter().find(same).map(|one| one.id)
    }

    pub(crate) fn close(&self) {
        *self.0.write() = None;
    }

    fn served(&self) -> Result<Arc<Served>> {
        let served = self.0.read().clone();
        served.ok_or_else(|| Error::unavailable("STOPPING", "Traza se está cerrando."))
    }
}

/// Whether what is being answered goes in the copy that somebody takes of the whole workspace.
/// They manage it, so it shows what everybody saved and not only what is theirs.
pub fn on_paper() -> bool {
    Req::current().is_some_and(|req| req.paper)
}

impl Served {
    async fn answer(&self, req: Arc<Req>, request: Request<Body>) -> Result<Response> {
        let work = AssertUnwindSafe(self.router.clone().oneshot(request)).catch_unwind();
        let Ok(Ok(mut response)) = req.scope(work).await else {
            return Err(Error::internal("handler panicked"));
        };
        match response.extensions_mut().remove::<Fault>() {
            Some(Fault(error)) => Err(error),
            None => Ok(response),
        }
    }
}

impl App {
    /// The query that shows everything on the page at a path, when it goes in the copy of a
    /// workspace. See [`Routes::keeps`](crate::Routes::keeps).
    pub fn keeps(&self, path: &str) -> Option<String> {
        let served = self.within.served().ok()?;
        served.kept.at(path).ok()?.value.clone()
    }

    /// What `viewer` reads at an address, to keep it apart from Traza: a file as it is, or a page
    /// without the parts of Traza around it nor anything to change.
    pub async fn paper(self: &Shared, viewer: &Viewer, address: &str) -> Result<Response> {
        let served = self.within.served()?;
        let request = Request::get(address).body(Body::empty()).map_err(Error::internal)?;
        let (path, query) = (request.uri().path(), request.uri().query().unwrap_or_default());
        served.answer(self.on_paper(viewer, path, query), request).await
    }

    /// What `viewer` gets from an operation of the API, asked from inside for a program of theirs.
    /// It is part of the request that is being answered.
    pub async fn call(self: &Shared, viewer: &Viewer, request: Request<Body>) -> Result<Response> {
        if !request.method().is_safe() {
            self.admits(viewer, request.uri().path())?;
        }
        let now = Req::current();
        let now = now.as_ref();
        let req = Req {
            app: self.clone(),
            trace: now
                .map_or_else(|| format!("call-{}", uuid::Uuid::new_v4()), |req| req.trace.clone()),
            visitor: now.map(|req| req.visitor.clone()).unwrap_or_default(),
            method: request.method().clone(),
            path: request.uri().path().to_owned(),
            query: request.uri().query().unwrap_or_default().to_owned(),
            viewer: Some(viewer.clone()),
            flash: None,
            paper: false,
            fields: Default::default(),
        };
        self.within.served()?.answer(Arc::new(req), request).await
    }

    /// A page that has no address of its own, drawn like the others of a copy.
    pub async fn drawn(self: &Shared, viewer: &Viewer, path: &str, page: Page) -> String {
        self.on_paper(viewer, path, "").scope(async { page.drawn() }).await
    }

    fn on_paper(self: &Shared, viewer: &Viewer, path: &str, query: &str) -> Arc<Req> {
        Arc::new(Req {
            app: self.clone(),
            trace: format!("copy-{}", uuid::Uuid::new_v4().simple()),
            visitor: String::new(),
            method: Method::GET,
            path: path.into(),
            query: query.into(),
            viewer: Some(viewer.reader()),
            flash: None,
            paper: true,
            fields: Default::default(),
        })
    }
}
