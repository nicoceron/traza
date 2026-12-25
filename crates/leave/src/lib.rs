//! Taking the work of a workspace along: a file that opens without Traza.

mod copy;
mod cover;
mod data;
mod pack;
mod place;
mod rewrite;
mod ui;

use traza_web::Routes;

/// The page to open first.
const COVER: &str = "Abrir aquí.html";
/// The spreadsheet.
const LISTS: &str = "Listas.xlsx";
/// The folder of the style sheets.
const LOOKS: &str = "estilos";

pub fn routes() -> Routes {
    ui::routes()
}
