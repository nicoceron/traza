//! Companies registered under an economic activity.

use std::collections::BTreeMap;

use traza_kit::Result;
use traza_net::{
    Evidence, Lake,
    lake::{all, eq, one_of},
};

use super::directory::{Company, Directory, POOL};

pub struct Trade {
    /// In alphabetical order, at most [`POOL`].
    pub companies: Vec<Company>,
    /// Rows of the registry that could not be used, by reason.
    pub left_out: BTreeMap<&'static str, u64>,
    /// Active companies by chamber of commerce, as the registry writes it, most first.
    pub chambers: Vec<(String, u64)>,
    /// The only chamber asked for.
    pub chamber: Option<String>,
    pub evidence: Evidence,
}

impl Trade {
    /// Active companies with the activity: the ones listed, or what the registry counts when
    /// they are too many to list.
    pub fn total(&self) -> u64 {
        if self.evidence.complete {
            return self.companies.len() as u64;
        }
        let asked = |name: &str| self.chamber.as_deref().is_none_or(|chamber| chamber == name);
        self.chambers.iter().filter(|(name, _)| asked(name)).map(|(_, count)| count).sum()
    }
}

/// Active companies whose main activity is one of these CIIU codes, in one chamber of commerce
/// or in all of them.
pub async fn trade(lake: &Lake, codes: &[String], chamber: Option<&str>) -> Result<Trade> {
    let active = || all([one_of("cod_ciiu_act_econ_pri", codes), eq("estado_matricula", "ACTIVA")]);
    let place = chamber.map(|name| eq("camara_comercio", name));
    let wanted = all(std::iter::once(active()).chain(place));
    let (reading, chambers) = tokio::try_join!(
        Directory::Registry.read(lake, wanted, POOL),
        Directory::Registry.tally(lake, "camara_comercio", active()),
    )?;
    Ok(Trade {
        companies: reading.companies,
        left_out: reading.left_out,
        chambers,
        chamber: chamber.map(str::to_owned),
        evidence: reading.evidence,
    })
}
