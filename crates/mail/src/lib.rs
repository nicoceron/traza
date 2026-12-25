//! Letters that Traza sends by email: what they say, how they look, and the queue where they
//! wait until the mail service of this installation takes them.
//!
//! Without a mail service everything else works the same. Links are then copied by hand.

mod letter;
mod look;
mod post;
mod queue;
mod settings;

use std::time::Duration;

use traza_db::{Key, Safe};
use traza_kit::Result;
use traza_web::App;

pub use letter::{Change, Letter};
pub use post::Trouble;
pub use queue::{Kind, Last, Order, State, about, last, standing, written};
pub use settings::{Settings, settings};

use post::Post;

/// The mail service of this installation. It is registered only when there is one.
pub struct Mailer {
    post: Post,
    safe: Safe,
}

impl Mailer {
    /// The address that letters come from, as people see it.
    pub fn from(&self) -> String {
        self.post.from()
    }

    /// Sends a letter at once, without the queue, to try the service out.
    pub async fn try_out(&self, to: &str, letter: &Letter) -> std::result::Result<(), Trouble> {
        // Mail programs hide a letter that carries the same name as an earlier one.
        let id = format!("prueba-{}", Key::random().as_str());
        self.post.send(&id, to, letter).await.map_err(|refusal| refusal.trouble)
    }
}

/// The mail service of the installation, if it has one.
pub fn mailer(app: &App) -> Option<&Mailer> {
    app.find()
}

/// Opens the service without a workspace, for the command that tries it out.
pub fn alone(settings: Settings, data: &std::path::Path) -> Result<Mailer> {
    Ok(Mailer { post: Post::new(settings)?, safe: Safe::of(data) })
}

/// Adds the mail service and the work that empties its queue.
pub fn install(app: App, settings: Option<Settings>) -> Result<App> {
    let Some(settings) = settings else { return Ok(app) };
    let mailer = alone(settings, &app.cfg.data)?;
    Ok(app.with(mailer).job("letters", Duration::from_secs(2), queue::run).job(
        "old-letters",
        Duration::from_secs(3600),
        queue::sweep,
    ))
}
