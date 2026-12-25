//! For people who do not know under which category the State buys what they sell. Starts from
//! the activity of their company and shows what companies like it have sold.

use traza_kit::{Result, fmt};
use traza_net::Lake;
use traza_web::{
    Html, Page, Shared, html,
    ui::{self, Section},
};

use super::{
    address::{Address, topic},
    parts::{MAIN, inside, sourced, unread, within},
};
use crate::{
    buyers::{
        activity::{Bought, Sold, sold_by},
        search::Search,
    },
    ciiu,
};

/// Activities to choose from at most.
const CHOICES: usize = 12;

/// The question, folded until somebody needs it.
pub fn help(address: &Address) -> Html {
    ui::more(
        "Buscar por la actividad de tu empresa",
        html! {
            div.stack.tight {
                p { "Escribe tu actividad económica o su código CIIU. Traza muestra qué categorías le han vendido al Estado las empresas con esa actividad." }
                (form(address))
            }
        },
    )
}

/// The answer, in a page of its own that leads to a category.
pub async fn page(app: &Shared, address: &Address, search: &Search) -> Page {
    let back = if search.is_empty() {
        "Compradores".to_owned()
    } else {
        format!("Quién compra {}", topic(search))
    };
    let found = ciiu::search(&address.actividad, CHOICES + 1);
    let page = match &found[..] {
        [] => Page::new("Ninguna actividad tiene esas palabras", Section::Buyers)
            .lead("Prueba con una sola palabra o con el código de cuatro números que aparece en tu RUT.")
            .body(form(address)),
        [(code, name)] => {
            let (work, asked) = (app.clone(), (*code).to_owned());
            let read = within(MAIN, async move { sold_by(work.get(), &asked).await }).await;
            sold(app.get(), address, code, name, read)
        }
        _ => choose(address, &found),
    };
    page.crumb(address.link("/customers", &[]), back)
}

fn form(address: &Address) -> Html {
    html! {
        form method="get" action="/customers" role="search" aria-label="Lo que venden empresas como la tuya" {
            @if !address.q.is_empty() { (ui::hidden("q", &address.q)) }
            @if let Some(code) = &address.dep { (ui::hidden("dep", code)) }
            div.row.end {
                (ui::text("actividad", "Actividad de tu empresa").value(address.actividad.trim())
                    .max(120).placeholder("4761 o papelería"))
                button.btn type="submit" { "Ver categorías" }
            }
        }
    }
}

/// Activities whose name has the words, to choose one.
fn choose(address: &Address, found: &[(&str, &str)]) -> Page {
    Page::new("Elige la actividad de tu empresa", Section::Buyers)
        .lead("Es la que aparece en tu RUT. Traza muestra qué categorías le han vendido al Estado las empresas que la tienen.")
        .body(html! {
            div.stack.tight {
                ul {
                    @for (code, name) in found.iter().take(CHOICES) {
                        li { a href=(address.link("/customers", &[("actividad", code)])) { (code) " " (name) } }
                    }
                }
                @if found.len() > CHOICES {
                    p.muted { "Hay más actividades con esas palabras. Agrega otra palabra para verlas." }
                }
            }
            (form(address))
        })
}

fn sold(lake: &Lake, address: &Address, code: &str, name: &str, read: Result<Sold>) -> Page {
    let page = Page::new("Qué le venden al Estado las empresas como la tuya", Section::Buyers)
        .lead(format!("La actividad {code} es {}.", inside(name)));
    let sold = match read {
        Ok(sold) => sold,
        Err(error) => {
            return page.body(html! { (unread(&error, "el registro mercantil")) (form(address)) });
        }
    };
    let bought = sold.bought.as_ref().ok().and_then(|bought| bought.evidence.as_ref());
    let read = std::iter::once(&sold.registry).chain(bought);
    sourced(
        page,
        lake,
        read,
        html! {
            div.stack.tight {
                (looked_at(code, &sold))
                @match &sold.bought {
                    _ if sold.companies == 0 => {},
                    Err(error) => (unread(error, "los contratos de SECOP II")),
                    Ok(bought) if bought.families.is_empty() => p {
                        "Ninguna aparece como proveedora en SECOP II. Busca con las palabras de lo que vendes."
                    },
                    Ok(bought) => (categories(address, bought)),
                }
            }
            section { h2 { "Buscar otra actividad" } (form(address)) }
        },
    )
}

/// Which companies are behind the answer, with the way to see them.
fn looked_at(code: &str, sold: &Sold) -> Html {
    let count = fmt::count(sold.companies as u64, "empresa activa", "empresas activas");
    html! {
        p {
            @if sold.companies == 0 {
                "El registro mercantil no tiene empresas activas con esa actividad."
            } @else {
                "Traza revisó " a href={ "/suppliers?q=" (code) } { (count) } " con esa actividad"
                @if !sold.registry.complete { ", las que renovaron su registro más tarde" }
                "."
            }
        }
    }
}

fn categories(address: &Address, bought: &Bought) -> Html {
    let blank = Address { familia: None, ..address.clone() };
    let most = bought.families.first().map_or(1, |(_, count)| *count).max(1) as f64;
    let rows: Vec<_> = bought
        .families
        .iter()
        .take(10)
        .map(|(class, count)| {
            let href = blank.link("/customers", &[("familia", class.digits())]);
            let share = *count as f64 / most * 100.0;
            (class.name(), Some(href), share, fmt::count(*count, "contrato", "contratos"))
        })
        .collect();
    html! {
        p { "Esto es lo que más han vendido en SECOP II. Elige lo que vendes para ver quién lo compra." }
        (ui::figure_list(&rows))
        p.muted { "Son las categorías más frecuentes, no las únicas." }
    }
}
