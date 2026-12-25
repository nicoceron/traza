//! Traza answering itself, without a connection: the pages of a copy that somebody takes along.

use std::{collections::BTreeMap, panic::AssertUnwindSafe, sync::Arc};

use axum::{Router, body::Body, response::Response};
use futures::FutureExt;
use http::{Method, Request};
use parking_lot::RwLock;
use tower::ServiceExt;
use traza_kit::{Error, Result};

use crate::{App, Fault, Page, Req, Shared, Viewer};

/// What the running server answers. It reaches the application and the application reaches it,
/// so the server clears it when it stops.
#[derive(Default)]
pub(crate) struct Within(RwLock<Option<Arc<Served>>>);

struct Served {
    router: Router,
    /// The query that each page of the copy of a workspace is asked with. `None` for the others.
    kept: matchit::Router<Option<String>>,
}

impl Within {
    pub(crate) fn open(
        &self,
        router: Router,
        paths: BTreeMap<String, Option<String>>,
    ) -> Result<()> {
        let mut kept = matchit::Router::new();
        for (path, query) in paths {
            kept.insert(path, query).map_err(Error::internal)?;
        }
        *self.0.write() = Some(Arc::new(Served { router, kept }));
        Ok(())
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
        let req = self.on_paper(viewer, path, query);
        let work = AssertUnwindSafe(served.router.clone().oneshot(request)).catch_unwind();
        let Ok(Ok(mut response)) = req.scope(work).await else {
            return Err(Error::internal("handler panicked"));
        };
        match response.extensions_mut().remove::<Fault>() {
            Some(Fault(error)) => Err(error),
            None => Ok(response),
        }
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
