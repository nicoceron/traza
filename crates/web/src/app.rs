use std::{
    any::{Any, TypeId},
    collections::HashMap,
    net::SocketAddr,
    path::PathBuf,
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering},
    },
    time::Duration,
};

use futures::future::{BoxFuture, join_all};
use http::request::Parts;
use serde::Serialize;
use traza_db::{Actor, Db, Pepper, looking};
use traza_kit::{Kind, Result, time};
use url::Url;

use crate::{Caller, Flash, Keeper, going::Going, within::Within};

/// Where AI agents connect.
pub const MCP: &str = "/mcp";

/// Where Traza is running.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Mode {
    /// One person on their own computer. No sign-in: only this computer can connect.
    Local,
    /// A shared installation behind a public address. Everyone signs in.
    Hosted,
}

#[derive(Debug, Clone)]
pub struct Config {
    pub mode: Mode,
    /// Folder that holds everything Traza writes.
    pub data: PathBuf,
    pub bind: SocketAddr,
    /// Public address without a trailing slash, such as `https://traza.example`.
    pub origin: Url,
    pub release: &'static str,
    /// Whether this process does the repeated work. A standby only answers.
    pub jobs: bool,
    /// Runs every job at this pace instead of its own, to try them out.
    pub pace: Option<Duration>,
}

impl Config {
    pub fn local(&self) -> bool {
        self.mode == Mode::Local
    }

    /// Absolute address of a path in this installation.
    pub fn link(&self, path: &str) -> String {
        format!("{}{path}", self.origin.as_str().trim_end_matches('/'))
    }
}

/// How the caller proved who they are.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Via {
    Local,
    Session,
    Bearer,
    /// Nobody did. They read a page that is open to anyone.
    Visitor,
}

/// The person or client behind a request.
#[derive(Debug, Clone, Serialize)]
pub struct Viewer {
    pub principal: String,
    pub tenant: Option<String>,
    pub name: String,
    pub email: Option<String>,
    pub workspace: String,
    pub roles: Vec<String>,
    pub permissions: Vec<String>,
    pub via: Via,
    /// Token that JSON clients of the browser session send back.
    pub csrf: Option<String>,
    /// Set when the workspace has no plan, so nothing can be saved in it.
    pub suspended: bool,
    pub news: Option<News>,
    /// The program that asks for them, when they are not the one at the page.
    pub through: Option<Through>,
}

/// A program that acts for the person of a request, such as an AI assistant they connected.
#[derive(Debug, Clone, Serialize)]
pub struct Through {
    /// The connection that they made with it. There is none on a computer where nobody signs in.
    pub connection: Option<String>,
    pub program: String,
    /// Whether they only let it look.
    pub reads: bool,
}

/// Something about the workspace that is worth saying on every page, and what to do about it.
#[derive(Debug, Clone, Serialize)]
pub struct News {
    pub text: String,
    pub href: &'static str,
    pub action: &'static str,
}

impl Viewer {
    pub fn can(&self, permission: &str) -> bool {
        self.permissions.iter().any(|held| held == "*" || held == permission)
    }

    /// Whether a program asks, with a key of its own or for a person.
    pub fn by_program(&self) -> bool {
        self.via == Via::Bearer || self.through.is_some()
    }

    /// The same person when they can only read, so no page offers them to change anything.
    pub(crate) fn reader(&self) -> Self {
        let permissions = looking(&self.permissions);
        Self { permissions, news: None, csrf: None, through: None, ..self.clone() }
    }

    fn actor(&self, trace: &str) -> Actor {
        let person = Actor::person(&self.principal, self.tenant.as_deref(), trace);
        match &self.through {
            None => person,
            Some(through) if through.reads => person.through(&through.program).reading(),
            Some(through) => person.through(&through.program),
        }
    }
}

/// Decides who is calling and whether the workspace may make changes.
pub trait Gate: Send + Sync {
    /// `Ok(None)` means nobody signed in. An error means the credential was wrong.
    fn identify(&self, app: &App, request: &Parts, trace: &str) -> Result<Option<Viewer>>;
    /// Refuses a change when the workspace is not allowed to make it.
    fn admits(&self, app: &App, viewer: &Viewer, path: &str) -> Result<()>;
    /// Counts a call that a program made with a key, or refuses it when no more are included.
    fn counts(&self, _app: &App, _viewer: &Viewer, _path: &str) -> Result<()> {
        Ok(())
    }
    /// Hears what a program did, by the name of the operation or of the tool that it used, and
    /// the status of the answer.
    fn hears(&self, _app: &App, _viewer: &Viewer, _did: &str, _status: u16) {}
    /// Whether Traza goes on working by itself for a workspace.
    fn works(&self, _app: &App, _tenant: &str) -> bool {
        true
    }
}

/// Something the search box can open.
#[derive(Debug, Clone, Serialize)]
pub struct Hit {
    /// Heading the result is listed under, such as `Empresas`.
    pub group: &'static str,
    pub title: String,
    /// One short line that tells this result from a similar one.
    pub detail: String,
    pub href: String,
}

/// Answers the search box with what one slice knows.
pub trait Finder: Send + Sync {
    /// At most `limit` results, best first. It runs on every keystroke, so it only reads what
    /// this installation stores.
    fn find(&self, caller: &Caller, query: &str, limit: usize) -> Result<Vec<Hit>>;
}

/// What the search box found.
#[derive(Debug, Default)]
pub struct Hits {
    /// In the order the slices were registered.
    pub all: Vec<Hit>,
    /// Some slice failed or took too long, so there may be more.
    pub partial: bool,
}

/// How long the search box waits for one slice.
const PATIENCE: Duration = Duration::from_secs(3);

type Work = Box<dyn Fn(Shared) -> BoxFuture<'static, Result<()>> + Send + Sync>;

/// Work that repeats while Traza runs. It finishes quickly when there is nothing to do.
pub struct Job {
    pub name: &'static str,
    pub every: Duration,
    pub run: Work,
}

/// Everything a handler can reach. Built once at startup.
pub struct App {
    pub db: Db,
    pub cfg: Config,
    pub pepper: Pepper,
    services: HashMap<TypeId, Box<dyn Any + Send + Sync>>,
    gate: Option<Box<dyn Gate>>,
    finders: Vec<Box<dyn Finder>>,
    pub(crate) keepers: Vec<Box<dyn Keeper>>,
    jobs: Vec<Job>,
    pub(crate) going: Going,
    pub(crate) within: Within,
}

pub type Shared = Arc<App>;

impl App {
    pub fn new(cfg: Config, db: Db, pepper: Pepper) -> Self {
        Self {
            db,
            cfg,
            pepper,
            services: HashMap::new(),
            gate: None,
            finders: Vec::new(),
            keepers: Vec::new(),
            jobs: Vec::new(),
            going: Going::default(),
            within: Within::default(),
        }
    }

    #[must_use]
    pub fn gate(mut self, gate: impl Gate + 'static) -> Self {
        self.gate = Some(Box::new(gate));
        self
    }

    /// Registers a service of one slice. Others reach it by type.
    #[must_use]
    pub fn with<T: Send + Sync + 'static>(mut self, service: T) -> Self {
        self.services.insert(TypeId::of::<T>(), Box::new(service));
        self
    }

    /// Adds results to the search box.
    #[must_use]
    pub fn finder(mut self, finder: impl Finder + 'static) -> Self {
        self.finders.push(Box::new(finder));
        self
    }

    /// Adds work that repeats while Traza runs.
    #[must_use]
    pub fn job<F>(
        mut self,
        name: &'static str,
        every: Duration,
        run: impl Fn(Shared) -> F + Send + Sync + 'static,
    ) -> Self
    where
        F: Future<Output = Result<()>> + Send + 'static,
    {
        self.jobs.push(Job { name, every, run: Box::new(move |app| Box::pin(run(app))) });
        self
    }

    pub fn jobs(&self) -> &[Job] {
        &self.jobs
    }

    /// What every slice finds for a text. Each one answers apart: one that fails or takes too
    /// long never hides what the others found.
    pub async fn search(&self, caller: &Caller, query: &str, each: usize) -> Hits {
        let work = (0..self.finders.len()).map(|slice| {
            let (caller, query) = (caller.clone(), query.to_owned());
            let find = move || caller.app.finders[slice].find(&caller, &query, each);
            tokio::time::timeout(PATIENCE, tokio::task::spawn_blocking(find))
        });
        let mut hits = Hits::default();
        for answer in join_all(work).await {
            match answer {
                Ok(Ok(Ok(found))) => hits.all.extend(found),
                Ok(Ok(Err(error))) if error.kind() == Kind::Forbidden => {}
                failed => {
                    tracing::warn!(?failed, "a slice did not answer the search box");
                    hits.partial = true;
                }
            }
        }
        hits
    }

    /// A service registered at startup.
    ///
    /// # Panics
    /// When the binary was assembled without it, which the first request would reveal.
    pub fn get<T: Send + Sync + 'static>(&self) -> &T {
        self.find().unwrap_or_else(|| panic!("service {} missing", std::any::type_name::<T>()))
    }

    pub fn find<T: Send + Sync + 'static>(&self) -> Option<&T> {
        self.services.get(&TypeId::of::<T>()).and_then(|service| service.downcast_ref())
    }

    pub(crate) fn identify(&self, request: &Parts, trace: &str) -> Result<Option<Viewer>> {
        self.gate.as_ref().map_or(Ok(None), |gate| gate.identify(self, request, trace))
    }

    pub(crate) fn admits(&self, viewer: &Viewer, path: &str) -> Result<()> {
        self.gate.as_ref().map_or(Ok(()), |gate| gate.admits(self, viewer, path))
    }

    /// Counts a call of a program, or refuses it when its workspace has no more.
    pub fn counts(&self, viewer: &Viewer, path: &str) -> Result<()> {
        self.gate.as_ref().map_or(Ok(()), |gate| gate.counts(self, viewer, path))
    }

    /// Remembers what a program did and how it went. See [`Gate::hears`].
    pub fn hears(&self, viewer: &Viewer, did: &str, status: u16) {
        if let Some(gate) = &self.gate {
            gate.hears(self, viewer, did, status);
        }
    }

    /// Whether repeated work goes on for a workspace. It stops for one that does not pay.
    pub fn works(&self, tenant: &str) -> bool {
        self.gate.as_ref().is_none_or(|gate| gate.works(self, tenant))
    }
}

/// Facts about the current request, readable anywhere while it is being answered.
pub struct Req {
    pub app: Shared,
    pub trace: String,
    /// Where it comes from, as far as limits need to know.
    pub visitor: String,
    pub method: http::Method,
    pub path: String,
    pub query: String,
    pub viewer: Option<Viewer>,
    pub flash: Option<Flash>,
    /// The answer is kept apart from Traza, where nothing can be pressed nor asked.
    pub paper: bool,
    pub(crate) fields: AtomicU32,
}

tokio::task_local! { static CURRENT: Arc<Req>; }

impl Req {
    /// The request being answered, or `None` in background work.
    pub fn current() -> Option<Arc<Self>> {
        CURRENT.try_with(Arc::clone).ok()
    }

    pub(crate) async fn scope<F: Future>(self: Arc<Self>, work: F) -> F::Output {
        if !self.paper {
            return CURRENT.scope(self, work).await;
        }
        let mut work = std::pin::pin!(CURRENT.scope(self, work));
        std::future::poll_fn(|cx| time::written_whole(|| work.as_mut().poll(cx))).await
    }

    /// An element identifier that no other field of the page has, not even after one of its
    /// regions is replaced with one from a later request.
    pub(crate) fn field_id() -> String {
        let Some(req) = Self::current() else { return "f0".into() };
        let number = req.fields.fetch_add(1, Ordering::Relaxed);
        let own: String = req.trace.chars().rev().take(6).collect();
        format!("f{number}-{own}")
    }

    /// Whether programs ask at an address, so it answers with data and never with a page.
    pub fn is_api(path: &str) -> bool {
        path.starts_with("/v1/")
            || path.starts_with("/health/")
            || matches!(path, MCP | "/oauth/token" | "/oauth/register" | "/oauth/revoke")
    }

    pub fn actor(&self) -> Actor {
        let actor = self
            .viewer
            .as_ref()
            .map_or_else(|| Actor::public(&self.trace), |viewer| viewer.actor(&self.trace));
        if self.paper { actor.reading() } else { actor }
    }

    /// The current address, as whoever wants to come back to it needs it.
    pub fn here(&self) -> String {
        if self.query.is_empty() {
            self.path.clone()
        } else {
            format!("{}?{}", self.path, self.query)
        }
    }

    /// The current address with one query parameter replaced or removed, back on the first page.
    pub fn with_param(&self, name: &str, value: Option<&str>) -> String {
        self.with_params(&[(name, value)])
    }

    /// The same with several of them.
    pub fn with_params(&self, changes: &[(&str, Option<&str>)]) -> String {
        let mut query = url::form_urlencoded::Serializer::new(String::new());
        for (key, old) in url::form_urlencoded::parse(self.query.as_bytes()) {
            let changed = changes.iter().any(|(name, _)| *name == key);
            if !changed && key != "cursor" && key != "pagina" {
                query.append_pair(&key, &old);
            }
        }
        for (name, value) in changes {
            if let Some(value) = value {
                query.append_pair(name, value);
            }
        }
        let query = query.finish();
        if query.is_empty() { self.path.clone() } else { format!("{}?{query}", self.path) }
    }
}

/// The signed-in viewer of the current request, for templates.
pub fn viewer() -> Option<Viewer> {
    Req::current().and_then(|req| req.viewer.clone())
}
