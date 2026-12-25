//! `cargo run -p traza-atlas --example dev` serves the Atlas with made-up rows of a few tables.

use traza_atlas::{SAMPLES, install, routes};

#[tokio::main]
async fn main() -> traza_kit::Result<()> {
    traza_access::dev::serve(3921, SAMPLES, routes(), install).await
}
