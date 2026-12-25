//! What leaves with a workspace: its people and what each one could do.

use traza_db::Tx;
use traza_kit::Result;
use traza_web::{App, Keeper, Listing};

use crate::{team, ui::can};

const PERSON: &[&str] = &["Nombre", "Correo", "Qué puede hacer", "Tiene acceso"];

pub struct Kept;

impl Keeper for Kept {
    fn lists(&self, _app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let people = team::everyone(tx)?.into_iter().map(|mate| {
            let role = can(&mate).0;
            let active = if mate.active { "Sí" } else { "No" };
            vec![mate.name, mate.email.unwrap_or_default(), role.into(), active.into()]
        });
        let people = people.collect();
        Ok(vec![Listing { name: "personas", one: "persona", columns: PERSON, rows: people }])
    }
}
