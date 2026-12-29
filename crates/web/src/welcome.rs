//! What an installation shows to whoever has not come in. Only one that offers itself to anybody
//! registers a [`Welcome`]. In the others nobody reads anything before signing in.

use traza_kit::{Error, Result};

use crate::{App, Req, Via, Viewer, limits::SlidingWindow};

/// Marks a route that anyone may read. See [`crate::Routes::open`].
#[derive(Debug, Clone, Copy)]
pub(crate) struct Open;

/// Open pages that one visitor may read in a minute. Each one can ask several public sources.
const VISITS: usize = 60;

type Real = Box<dyn Fn(&App) -> bool + Send + Sync>;

/// The public side of an installation that anybody can join.
pub struct Welcome {
    /// Parts that its bar names, with their addresses.
    pub parts: Vec<(&'static str, &'static str)>,
    /// Where an account begins, and what its button says.
    pub start: (&'static str, String),
    /// Whether what the pages show is real. Search engines never keep made-up data.
    real: Real,
    visits: SlidingWindow,
}

impl Welcome {
    pub fn new(
        parts: Vec<(&'static str, &'static str)>,
        start: (&'static str, String),
        real: impl Fn(&App) -> bool + Send + Sync + 'static,
    ) -> Self {
        Self { parts, start, real: Box::new(real), visits: SlidingWindow::per_minute(VISITS) }
    }

    pub fn real(&self, app: &App) -> bool {
        (self.real)(app)
    }
}

impl App {
    /// The public side of this installation, when it has one.
    pub fn welcome(&self) -> Option<&Welcome> {
        self.find()
    }
}

impl Viewer {
    /// Someone who has not come in and reads what is public. They have no workspace, so nothing
    /// of anybody can reach them nor be written by them.
    fn visitor() -> Self {
        Self {
            principal: String::new(),
            tenant: None,
            name: String::new(),
            email: None,
            workspace: String::new(),
            roles: Vec::new(),
            permissions: vec!["entity:read".into()],
            via: Via::Visitor,
            csrf: None,
            suspended: false,
            news: None,
            through: None,
        }
    }
}

/// Lets someone read an open page without having come in.
pub(crate) fn visit(app: &App, req: &Req, open: bool) -> Result<Viewer> {
    let Some(welcome) = app.welcome().filter(|_| open) else {
        return Err(Error::unauthorized("UNAUTHORIZED", "Inicia sesión para continuar."));
    };
    welcome.visits.admit(&req.visitor).map_err(|wait| {
        let seconds = wait.as_secs().max(1);
        Error::rate_limited(
            "RATE_LIMITED",
            format!("Abriste muchas páginas. Intenta de nuevo en {seconds} segundos."),
        )
        .with("retry_after_seconds", seconds)
    })?;
    Ok(Viewer::visitor())
}
