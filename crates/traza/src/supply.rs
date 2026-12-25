//! Where the data of this installation comes from. A person chooses on the page `/datos` or
//! with `traza datos`, and the choice stays.

use std::sync::Arc;

use parking_lot::Mutex;
use traza_db::{Actor, Db, Event, Tx};
use traza_kit::{Result, choice};
use traza_net::{Access, Lake, Net};
use traza_web::{App, ui::Live};

use crate::slices;

choice! {
    pub enum Supply {
        /// Nothing leaves this computer and nothing is invented.
        Off = "apagados" => "Sin datos",
        /// Made-up companies and purchases, to look around.
        Sample = "ejemplo" => "Datos de ejemplo",
        /// Small questions to the official source when someone opens something.
        Live = "vivo" => "Datos en vivo",
        /// The same, plus complete copies of the main tables. Only the command line opens it.
        Full = "completos" => "Datos completos",
    }
}

impl Supply {
    fn access(self) -> Access {
        match self {
            Self::Off | Self::Sample => Access::Off,
            Self::Live => Access::OnDemand,
            Self::Full => Access::Bulk,
        }
    }

    /// One sentence for the person who chooses.
    pub fn meaning(self) -> &'static str {
        match self {
            Self::Off => "Traza no lee ninguna fuente. Solo ves lo que ya guardaste.",
            Self::Sample => "Empresas y compras inventadas para conocer Traza sin conectarse.",
            Self::Live => {
                "Cada vez que abres algo, Traza le pregunta a la fuente oficial y muestra lo que dice hoy."
            }
            Self::Full => {
                "Traza le pregunta a la fuente oficial y también guarda una copia de las tablas principales, que renueva cada día."
            }
        }
    }

    pub fn status(self) -> Live {
        Live { on: self != Self::Off, label: self.label().into() }
    }
}

const SETTING: &str = "data_supply";

/// What the installation has chosen.
pub fn chosen(db: &Db) -> Result<Supply> {
    db.read(&Actor::system("supply"), read)
}

fn read(tx: &Tx) -> Result<Supply> {
    Ok(tx.setting(SETTING)?.unwrap_or(Supply::Off))
}

/// Saves a choice. It takes effect with [`Supplier::apply`], here or in the program that is
/// open.
pub fn choose(tx: &Tx, supply: Supply) -> Result<()> {
    let before = read(tx)?;
    if before == supply {
        return Ok(());
    }
    tx.set_setting(SETTING, &supply)?;
    let event = Event::new("data_supply_changed", "update", "installation", "data_supply");
    tx.audit(event.meta("before", before).meta("after", supply))?;
    Ok(())
}

/// Keeps what is chosen in effect while Traza runs.
pub struct Supplier {
    /// The demonstration always shows its own data.
    demo: bool,
    now: Mutex<Option<Supply>>,
}

impl Supplier {
    pub fn new(demo: bool) -> Self {
        Self { demo, now: Mutex::new(None) }
    }

    pub fn demo(&self) -> bool {
        self.demo
    }

    pub fn now(&self) -> Supply {
        self.now.lock().unwrap_or(Supply::Off)
    }

    /// Puts the current choice into effect. Made-up rows and real ones are never together: the
    /// sample tables go before the source is opened, and come after it is closed.
    pub fn apply(app: &App) -> Result<()> {
        let supplier = app.get::<Arc<Self>>();
        let supply = if supplier.demo { Supply::Sample } else { chosen(&app.db)? };
        let mut now = supplier.now.lock();
        if *now == Some(supply) {
            return Ok(());
        }
        let (net, lake) = (app.get::<Arc<Net>>(), app.get::<Lake>());
        if supply == Supply::Sample {
            net.set_access(supply.access());
            for sample in slices::SAMPLES.iter().copied().flatten() {
                lake.load_sample(sample)?;
            }
        } else {
            for table in lake.downloaded()?.iter().filter(|table| table.manifest.sample) {
                lake.drop_table(&table.manifest.dataset)?;
            }
            net.set_access(supply.access());
        }
        *now = Some(supply);
        tracing::info!(%supply, "data supply");
        Ok(())
    }
}
