//! What the assistant needs to work: a key of Claude, the model that answers and the most that a
//! month may cost. Whoever operates the installation decides the three.

use std::sync::Arc;

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use tokio::sync::Semaphore;
use traza_db::{Event, Safe, Tx};
use traza_kit::{
    Check, Error, Result, Rule, Str, choice,
    env::{self, Secret},
    rule, time,
};
use traza_source::month::Month;
use traza_web::Config;

/// Whoever decides where the data comes from decides this too.
pub const OPERATE: &str = "source:operate";
const VARIABLE: &str = "TRAZA_CLAUDE_KEY";
const SETTING: &str = "assistant";
/// Letters of the shortest key.
const SHORTEST: usize = 20;
/// Questions that are answered at the same time, and the ones that may wait besides them.
const AT_ONCE: usize = 3;
const WAITING: usize = 20;

choice! {
    /// The models that may answer. Another one may finish an answer that these refuse.
    pub enum Model {
        Opus = "claude-opus-5-6" => "Claude Opus 5.6",
        Sonnet = "claude-sonnet-5-6" => "Claude Sonnet 5.6",
    }
}

impl Model {
    pub const fn about(self) -> &'static str {
        match self {
            Self::Opus => "El que mejor responde preguntas con varios pasos.",
            Self::Sonnet => "Cuesta la mitad y responde bien preguntas sencillas.",
        }
    }
}

#[derive(Debug, Serialize, Deserialize)]
struct Kept {
    /// Sealed with the vault of the workspace.
    key: Option<String>,
    model: Model,
    /// In dollars of the United States.
    month_usd: u32,
}

impl Default for Kept {
    fn default() -> Self {
        Self { key: None, model: Model::Opus, month_usd: 20 }
    }
}

/// Who gave the key.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Giver {
    /// The configuration of the installation, which no page can change.
    Installation,
    Page,
}

/// How the assistant is set up now.
#[derive(Debug, Clone, Copy)]
pub struct Setup {
    pub key: Option<Giver>,
    pub model: Model,
    pub month_usd: u32,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Change {
    /// Without one, the key stays as it is.
    #[serde(default)]
    pub key: Option<Str<1, 400>>,
    pub model: Model,
    pub month_usd: u32,
}

impl Check for Change {
    fn check(&self) -> Result<(), Rule> {
        let shaped =
            |key: &Str<1, 400>| key.len() >= SHORTEST && key.bytes().all(|b| b.is_ascii_graphic());
        rule!(self.key.as_ref().is_none_or(shaped), "AGENT_KEY_INVALID", "key");
        rule!((1..=1_000).contains(&self.month_usd), "AGENT_MONTH_INVALID", "month_usd");
        Ok(())
    }
}

/// What a month has cost until now.
#[derive(Debug, Clone, Copy, Default)]
pub struct Spent {
    pub questions: u64,
    pub cost_usd: Decimal,
}

/// The assistant of this installation, whether it has a key or not.
pub struct Assistant {
    given: Option<Secret>,
    safe: Safe,
    /// Lets the questions in one by one.
    pub(super) turns: Arc<Semaphore>,
    /// Places for the ones that wait.
    pub(super) places: Arc<Semaphore>,
}

pub fn disabled() -> Error {
    Error::unavailable("AGENT_DISABLED", "El asistente está apagado en esta instalación.")
}

impl Assistant {
    pub fn new(cfg: &Config) -> Result<Self> {
        Ok(Self {
            given: env::secret(VARIABLE, SHORTEST)?,
            safe: Safe::of(&cfg.data),
            turns: Arc::new(Semaphore::new(AT_ONCE)),
            places: Arc::new(Semaphore::new(AT_ONCE + WAITING)),
        })
    }

    pub fn setup(&self, tx: &Tx) -> Result<Setup> {
        let Kept { key, model, month_usd } = kept(tx)?;
        let given = self.given.as_ref().map(|_| Giver::Installation);
        Ok(Setup { key: given.or(key.map(|_| Giver::Page)), model, month_usd })
    }

    fn key(&self, kept: &Kept) -> Result<Option<Secret>> {
        if self.given.is_some() {
            return Ok(self.given.clone());
        }
        let open = |sealed: &String| Ok(Secret::new(self.safe.vault()?.unseal(sealed)?));
        kept.key.as_ref().map(open).transpose()
    }

    /// The key and the model, when there is a key and this month still has money.
    pub(super) fn open(&self, tx: &Tx) -> Result<(Secret, Model)> {
        let kept = kept(tx)?;
        let key = self.key(&kept)?.ok_or_else(disabled)?;
        let month = Month::of(tx.now());
        if spent(tx, month)?.cost_usd < Decimal::from(kept.month_usd) {
            return Ok((key, kept.model));
        }
        let again = time::date(month.ends().local_date());
        Err(Error::rate_limited(
            "AGENT_MONTH_SPENT",
            format!("El asistente ya gastó lo que tenía para este mes. Vuelve el {again}."),
        ))
    }

    /// The key that is in use, for whoever may change it.
    pub fn current(&self, tx: &Tx) -> Result<Option<Secret>> {
        tx.require(OPERATE)?;
        self.key(&kept(tx)?)
    }

    pub fn change(&self, tx: &Tx, change: &Change) -> Result<()> {
        tx.require(OPERATE)?;
        if self.given.is_some() && change.key.is_some() {
            return Err(Error::conflict(
                "AGENT_KEY_GIVEN",
                "La clave viene de la configuración de la instalación. Cámbiala allí.",
            )
            .on("key"));
        }
        let before = kept(tx)?;
        let key = match &change.key {
            Some(key) => Some(self.safe.vault()?.seal(key)?),
            None => before.key,
        };
        let after = Kept { key, model: change.model, month_usd: change.month_usd };
        let event = Event::new("assistant.changed", OPERATE, "assistant", SETTING)
            .meta("model", after.model)
            .meta("month_usd", after.month_usd)
            .meta("new_key", change.key.is_some());
        tx.audit(event)?;
        tx.set_setting(SETTING, &after)
    }

    /// Forgets the key that a page gave.
    pub fn forget(&self, tx: &Tx) -> Result<()> {
        tx.require(OPERATE)?;
        tx.audit(Event::new("assistant.key.removed", OPERATE, "assistant", SETTING))?;
        tx.set_setting(SETTING, &Kept { key: None, ..kept(tx)? })
    }
}

fn kept(tx: &Tx) -> Result<Kept> {
    Ok(tx.setting(SETTING)?.unwrap_or_default())
}

/// What every workspace of the installation has spent in a month.
pub fn spent(tx: &Tx, month: Month) -> Result<Spent> {
    let rows = tx.all(
        "SELECT questions, cost_usd FROM assistant_month WHERE month = ?",
        [month.to_string()],
        |row| Ok((row.get::<_, i64>(0)?, row.get::<_, String>(1)?)),
    )?;
    rows.into_iter().try_fold(Spent::default(), |all, (questions, cost)| {
        let cost: Decimal = cost.parse().map_err(Error::internal)?;
        Ok(Spent {
            questions: all.questions + questions.unsigned_abs(),
            cost_usd: all.cost_usd + cost,
        })
    })
}
