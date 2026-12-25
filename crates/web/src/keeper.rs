//! What each slice knows about leaving: the names of what a workspace keeps, its lists for a
//! spreadsheet, and the files that disappear with it.

use traza_db::Tx;
use traza_kit::Result;

use crate::App;

/// Something saved that has a name people would recognize.
#[derive(Debug, Clone)]
pub struct Keepsake {
    /// Its page or its file, such as `/cases/case_1`.
    pub address: String,
    pub name: String,
    /// Whether it is a file, whose name brings its ending. It goes beside the page about it.
    pub file: bool,
}

impl Keepsake {
    pub fn page(address: impl Into<String>, name: impl Into<String>) -> Self {
        Self { address: address.into(), name: name.into(), file: false }
    }

    pub fn file(address: impl Into<String>, name: impl Into<String>) -> Self {
        Self { address: address.into(), name: name.into(), file: true }
    }
}

/// A list for a spreadsheet.
#[derive(Debug, Clone)]
pub struct Listing {
    /// What it lists, such as `casos`, and one of them.
    pub name: &'static str,
    pub one: &'static str,
    pub columns: &'static [&'static str],
    pub rows: Vec<Vec<String>>,
}

/// Why a workspace cannot be erased today, and where somebody can change that.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Obstacle {
    pub text: String,
    pub href: String,
    pub action: &'static str,
}

/// One slice, when a workspace takes its work along or asks to be deleted.
pub trait Keeper: Send + Sync {
    /// Everything of the workspace that has a page of its own or is a file. What no other page
    /// links to is found here.
    fn names(&self, _app: &App, _tx: &Tx) -> Result<Vec<Keepsake>> {
        Ok(Vec::new())
    }

    fn lists(&self, _app: &App, _tx: &Tx) -> Result<Vec<Listing>> {
        Ok(Vec::new())
    }

    /// What has to be solved before the workspace is erased.
    fn obstacles(&self, _app: &App, _tx: &Tx) -> Result<Vec<Obstacle>> {
        Ok(Vec::new())
    }

    /// Erases the files of the workspace that are outside the database, and says how many there
    /// were. Doing it again changes nothing.
    fn erase(&self, _app: &App, _tx: &Tx) -> Result<u64> {
        Ok(0)
    }
}

impl App {
    #[must_use]
    pub fn keeper(mut self, keeper: impl Keeper + 'static) -> Self {
        self.keepers.push(Box::new(keeper));
        self
    }

    pub fn keepers(&self) -> impl Iterator<Item = &dyn Keeper> {
        self.keepers.iter().map(AsRef::as_ref)
    }
}
