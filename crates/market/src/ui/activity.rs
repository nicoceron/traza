//! For people who do not know under which category the State buys what they sell. Starts from
//! the activity of their company and shows what companies like it have sold.

use traza_kit::{Result, fmt};
use traza_web::{Html, Shared, html, ui};

use super::{
    address::Address,
    parts::{EXTRA, inside, unread, within},
};
use crate::{
    buyers::activity::{Sold, sold_by},
    ciiu,
};

/// Folded until somebody asks. Never narrows the search by itself.
pub async fn help(app: &Shared, address: &Address) -> Html {
    let asked = address.actividad.trim();
    let body = if asked.is_empty() {
        html! {}
    } else {
        answer(app, address, asked).await
    };
    html! {
        details.more open[!asked.is_empty()] {
            summary { "Buscar por la actividad de tu empresa" }
            div.stack.tight {
                p { "Escribe tu actividad económica o su código CIIU. Traza muestra qué categorías le han vendido al Estado las empresas con esa actividad." }
                form method="get" action="/customers" role="search" {
                    @if !address.q.is_empty() { (ui::hidden("q", &address.q)) }
                    @if let Some(code) = &address.dep { (ui::hidden("dep", code)) }
                    div.row.end {
                        (ui::text("actividad", "Actividad de tu empresa").value(asked).max(120).placeholder("4761 o papelería"))
                        button.btn type="submit" { "Ver categorías" }
                    }
                }
                (body)
            }
        }
    }
}

async fn answer(app: &Shared, address: &Address, asked: &str) -> Html {
    let Some(name) = ciiu::name(asked) else { return choose(address, asked) };
    let (work, code) = (app.clone(), asked.to_owned());
    let read = within(EXTRA, async move { sold_by(work.get(), &code).await }).await;
    html! {
        p { strong { (asked) } " " (name) }
        (categories(address, read))
    }
}

/// Activities whose name has the words, to choose one.
fn choose(address: &Address, asked: &str) -> Html {
    let found = ciiu::search(asked, 12);
    html! {
        @if found.is_empty() {
            p { "Ninguna actividad del CIIU tiene esas palabras. Prueba con una sola palabra o con el código de cuatro números que aparece en tu RUT." }
        } @else {
            p { "Elige la que aparece en tu RUT." }
            ul {
                @for (code, name) in found {
                    li { a href=(address.link("/customers", &[("actividad", code)])) { (code) " " (name) } }
                }
            }
        }
    }
}

fn categories(address: &Address, read: Result<Sold>) -> Html {
    let sold = match read {
        Ok(sold) => sold,
        Err(error) => return unread(&error, "el registro mercantil"),
    };
    let classes = match &sold.classes {
        Ok(classes) => classes,
        Err(error) => return unread(error, "los contratos de SECOP II"),
    };
    if classes.is_empty() {
        return html! {
            p { "Ninguna de las " (fmt::count(sold.companies as u64, "empresa revisada", "empresas revisadas")) " con esa actividad aparece como proveedora en SECOP II. Busca con palabras." }
        };
    }
    let blank = Address { familia: None, ..address.clone() };
    html! {
        p {
            "Se revisaron " (fmt::count(sold.companies as u64, "empresa", "empresas")) " con esa actividad"
            @if !sold.complete { ", que no son todas las que hay" }
            ". Esto le han vendido al Estado."
        }
        ul {
            @for (class, count) in classes.iter().take(10) {
                li {
                    a href=(blank.link("/customers", &[("familia", class.digits())])) { (class.name()) }
                    ", " (fmt::count(*count, "contrato", "contratos"))
                }
            }
        }
        p.muted { "Son las categorías más frecuentes, no las únicas. Elige la que describa lo que vendes, por ejemplo " (inside(&classes[0].0.name())) "." }
    }
}
