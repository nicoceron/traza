//! The first page.

use traza_web::{
    Caller, Out, Page, Routes, html,
    ui::{self, Section},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/", home)
}

async fn home(_: Caller) -> Out<Page> {
    Ok(Page::new("Traza", Section::Home).body(html! { (ui::btn("/datos", "Datos")) }))
}
