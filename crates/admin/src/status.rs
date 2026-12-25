//! Whether Traza and its sources answer now, said to people who do not run them.

use serde::Serialize;
use traza_db::Tx;
use traza_kit::{At, Result, choice};
use traza_net::{Access, Lake};
use traza_source::{
    capability::{self, Serving, State},
    catalog,
    runtime::{self, Stock},
};
use traza_web::App;

choice! {
    pub enum Health {
        Working = "operational" => "Funciona",
        Limited = "degraded" => "Funciona con límites",
        Off = "disabled" => "Apagado",
        Down = "unavailable" => "No responde",
    }
}

/// One part of Traza that people notice when it stops.
#[derive(Debug, Clone, Serialize)]
pub struct Component {
    /// The group of sources, or the name of another part.
    pub key: String,
    pub label: &'static str,
    pub status: Health,
    pub checked_at: At,
    pub explanation: String,
    /// Since when it is paused.
    #[serde(skip)]
    pub since: Option<At>,
}

#[derive(Debug, Clone, Serialize)]
pub struct Status {
    pub schema_version: &'static str,
    pub ready: bool,
    pub checked_at: At,
    pub components: Vec<Component>,
    /// Parts that failed without a name for people. Here every part has one.
    pub unlisted_unavailable: u8,
}

impl Status {
    /// Parts in one state, in the order people know them.
    pub fn with(&self, health: Health) -> impl Iterator<Item = &Component> {
        self.components.iter().filter(move |component| component.status == health)
    }
}

/// Everything that can really be checked now. Asking at all proves that the records answer.
pub fn status(tx: &Tx, app: &App) -> Result<Status> {
    tx.require("support:write")?;
    let lake = app.get::<Lake>();
    let mut components = vec![
        part(
            tx,
            "workspace_records",
            "Casos, informes y registros privados",
            Health::Working,
            "Se pueden abrir y guardar.",
        ),
        match lake.net().access() {
            Access::Off => part(
                tx,
                "live_queries",
                "Consultas en vivo a las fuentes",
                Health::Off,
                "Están apagadas. Traza responde con lo que ya guardó.",
            ),
            Access::OnDemand | Access::Bulk => part(
                tx,
                "live_queries",
                "Consultas en vivo a las fuentes",
                Health::Working,
                "Están encendidas. Traza pregunta a cada fuente cuando hace falta.",
            ),
        },
        if app.cfg.jobs {
            part(
                tx,
                "scheduled_work",
                "Trabajo recurrente",
                Health::Working,
                "Los seguimientos y los lotes se hacen solos.",
            )
        } else {
            part(
                tx,
                "scheduled_work",
                "Trabajo recurrente",
                Health::Off,
                "Aquí no se hace solo. Los seguimientos esperan a que alguien lo encienda.",
            )
        },
    ];
    for serving in capability::all(tx)? {
        components.push(source(tx, lake, serving)?);
    }
    Ok(Status {
        schema_version: "service-status/1",
        ready: true,
        checked_at: tx.now(),
        components,
        unlisted_unavailable: 0,
    })
}

fn part(
    tx: &Tx,
    key: &str,
    label: &'static str,
    status: Health,
    explanation: impl Into<String>,
) -> Component {
    Component {
        key: key.into(),
        label,
        status,
        checked_at: tx.now(),
        explanation: explanation.into(),
        since: None,
    }
}

/// What people read about a source whose stored copy cannot be opened.
pub const DAMAGED: &str =
    "Traza no puede abrir la copia que guarda de estos datos. Hay que descargarla de nuevo.";

fn source(tx: &Tx, lake: &Lake, serving: Serving) -> Result<Component> {
    let id = &serving.capability_id;
    let label = catalog::find(id).map_or("Fuente", |binding| binding.label);
    let since = serving.since.filter(|_| serving.state != State::Active);
    let (status, explanation) = if serving.state == State::Active {
        let (status, explanation) = match runtime::stock(tx, lake, id)? {
            Stock::Nothing => (Health::Off, "Esta instalación no tiene estos datos."),
            Stock::Damaged => (Health::Down, DAMAGED),
            Stock::Sample => {
                (Health::Limited, "Responde con datos de ejemplo, inventados para probar Traza.")
            }
            Stock::Published => (Health::Working, "Cada resultado dice su fuente y su fecha."),
        };
        (status, explanation.into())
    } else {
        // What was already saved with it is affected even where its data was never downloaded.
        let message = serving.customer_message;
        (Health::Down, message.unwrap_or_else(|| "Está en pausa mientras se revisa.".into()))
    };
    Ok(Component { since, ..part(tx, id, label, status, explanation) })
}
