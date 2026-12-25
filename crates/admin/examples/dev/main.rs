//! `cargo run -p traza-admin --example dev` and open <http://localhost:3918/support>.
//!
//! Everything here is invented. The addresses under `/muestra` stand in for the slices whose
//! failures people ask about. With `MUESTRA_MODO=hosted` the pages speak as they do in a shared
//! installation, and the cookie `traza-persona=nadie` is someone who has not signed in.

mod failing;
mod people;

use traza_cases::Cases;
use traza_kit::Result;
use traza_web::Mode;

const PORT: u16 = 3918;
/// A small invented city layer and the list that says it is the current one, so there is a source
/// to pause.
const LAYERS: [&str; 2] = [
    r#"{"dataset": "geo-layers", "name": "Ediciones de las capas de ciudad (ejemplo)",
    "columns": [["layer_id", "text"], ["revision_id", "text"], ["dataset", "text"],
                ["current", "checkbox"], ["manifest", "text"]],
    "index": [],
    "rows": [{"layer_id": "bogota-hazard-torrential", "current": "true", "manifest": "{}",
              "revision_id": "20261201T074100Z-3f1c2b9a7d50",
              "dataset": "geo-bogota-hazard-torrential-20261201T074100Z"}]}"#,
    r#"{"dataset": "geo-bogota-hazard-torrential-20261201T074100Z",
    "name": "Amenaza por avenidas torrenciales (ejemplo)",
    "columns": [["fid", "number"], ["cell", "number"], ["level", "text"], ["area_m2", "number"]],
    "index": ["cell"],
    "rows": [{"fid": "1", "cell": "101", "level": "Alta", "area_m2": "18268.6"},
             {"fid": "2", "cell": "102", "level": "Baja", "area_m2": "9120.4"}]}"#,
];

#[tokio::main]
async fn main() -> Result<()> {
    let routes = traza_admin::routes()
        .merge(traza_source::routes())
        .merge(traza_cases::routes())
        .merge(failing::routes());
    traza_access::dev::serve(PORT, &LAYERS, routes, |mut app| {
        people::load(&app.db).expect("the sample people are valid");
        if std::env::var("MUESTRA_MODO").is_ok_and(|mode| mode == "hosted") {
            app.cfg.mode = Mode::Hosted;
        }
        let app = app
            .gate(people::Doors)
            .with(Cases::new().hook(failing::Sample).hook(traza_source::Hooks));
        traza_admin::install(traza_source::install(app))
    })
    .await
}
