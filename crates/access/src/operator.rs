//! Who answers for this installation when it serves the public. An installation that somebody keeps
//! for their own team has none, and its pages say so.

use std::{fs, path::Path};

use serde::Deserialize;
use traza_kit::{Error, Result};
use traza_web::App;

use crate::Settings;

/// Whoever runs the service, as `operator.toml` writes them.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Operator {
    pub name: String,
    pub address: String,
    pub phone: Option<String>,
    /// Mailbox for questions about the service.
    pub support: String,
    /// Mailbox for whoever asks about their own data.
    pub privacy: String,
    pub privacy_note: Option<String>,
    /// Where the data is, to complete «Los datos están en».
    pub place: Option<String>,
    /// Hours to tell customers about an incident.
    pub incident_hours: Option<u32>,
    /// Address of the data processing agreement.
    pub agreement: Option<String>,
}

impl Operator {
    /// The one that this program was made for.
    pub(crate) fn usual() -> Self {
        toml::from_str(include_str!("../operator.toml")).expect("operator.toml is valid")
    }

    pub(crate) fn from_file(path: &Path) -> Result<Self> {
        let wrong = |why: String| {
            let path = path.display();
            Error::invalid("OPERATOR_INVALID", format!("{path} no se puede usar. {why}"))
        };
        let text = fs::read_to_string(path).map_err(|error| wrong(error.to_string()))?;
        toml::from_str(&text).map_err(|error| wrong(error.to_string()))
    }
}

/// Whoever answers for this installation, when it serves the public.
pub(crate) fn operator(app: &App) -> Option<&Operator> {
    app.find::<Settings>()?.operator.as_ref()
}
