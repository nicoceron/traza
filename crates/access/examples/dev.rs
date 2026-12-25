//! `cargo run -p traza-access --example dev` and open <http://localhost:3920/team>.
//!
//! It opens as the owner of this computer, without signing in. The `hosted` example shows the
//! same pages the way people see them from other computers.

#[tokio::main]
async fn main() -> traza_kit::Result<()> {
    traza_access::dev::serve(3920, &[], traza_access::routes(), traza_access::install).await
}
