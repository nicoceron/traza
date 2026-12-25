//! What a buying unit has announced: processes that are open and plans for the coming months.

use traza_kit::{Result, text::excerpt, time};
use traza_web::{
    Html, html,
    ui::{self, Column, cell, num},
};

use crate::{
    buyers::announced::{Announced, Announcement},
    ui::{
        address::{Address, Stage},
        announced::{closing, source_link, starting},
        parts::{amount, unread_part},
        save,
    },
};

pub fn processes(address: &Address, found: &Result<Announced>) -> Html {
    let columns = [Column::new("Qué pide"), Column::fit("Cierra"), Column::num("Precio base")];
    let row = |item: &Announcement| {
        vec![cell(announcement(item)), cell(closing(item)), num(amount(item.price))]
    };
    html! {
        section id="procesos" {
            h2 { "Procesos abiertos" }
            @match found {
                Err(error) => (unread_part(error, "los procesos de SECOP II")),
                Ok(found) if found.items.is_empty() => p {
                    "No tiene ninguno con esas palabras. Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) "."
                },
                Ok(found) => {
                    (ui::table(columns).label("Procesos abiertos").rows(found.items.iter().map(row)))
                    @if save::allowed() {
                        (ui::small_btn(&address.link("/customers", &[("etapa", Stage::Processes.as_str())]), "Elegir procesos para guardar"))
                    }
                }
            }
        }
    }
}

pub fn plans(address: &Address, found: &Result<Announced>) -> Html {
    let columns =
        [Column::new("Qué planea"), Column::fit("Empieza"), Column::num("Valor previsto")];
    let row = |item: &Announcement| {
        vec![cell(announcement(item)), cell(starting(item)), num(amount(item.price))]
    };
    html! {
        section id="planes" {
            h2 { "Planes de compra" }
            @match found {
                Err(error) => (unread_part(error, "los planes de compra de SECOP II")),
                Ok(found) if found.items.is_empty() => p {
                    "No aparece ningún plan futuro con esas palabras. Así estaba SECOP II el " (time::moment(found.evidence.fetched_at)) "."
                },
                Ok(found) => {
                    (ui::table(columns).label("Planes de compra").rows(found.items.iter().map(row)))
                    @if save::allowed() {
                        (ui::small_btn(&address.link("/customers", &[("etapa", Stage::Plans.as_str())]), "Elegir planes para guardar"))
                    }
                }
            }
        }
    }
}

fn announcement(item: &Announcement) -> Html {
    html! {
        (excerpt(&item.record.description, 220))
        small { (source_link(item.record.source_url.as_deref())) }
    }
}
