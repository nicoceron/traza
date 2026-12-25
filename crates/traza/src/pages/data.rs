//! Where the data comes from, and what Traza would keep if its owner allowed it.

use std::sync::Arc;

use serde::Deserialize;
use traza_kit::unchecked;
use traza_web::{
    Caller, Form, Html, Out, Page, Response, Routes, html, redirect_with,
    ui::{self, Section, Tone},
};

use super::copies;
use crate::supply::{self, Supplier, Supply};

pub(super) fn routes() -> Routes {
    Routes::new().page("/datos", data).form("/datos", choose)
}

/// Changing where everybody's data comes from belongs to who looks after the installation.
pub(super) const PERMISSION: &str = "source:operate";

async fn data(caller: Caller) -> Out<Page> {
    // Someone may have just changed it from the terminal.
    Supplier::apply(&caller.app)?;
    let supplier = caller.get::<Arc<Supplier>>();
    let now = supplier.now();
    Ok(Page::new("Datos", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(now.meaning())
        .body(html! {
            @if supplier.demo() {
                (ui::note(Tone::Info, "", "Esta es la demostración. Para usar datos reales, cierra Traza y ábrela sin la palabra demo."))
            } @else {
                (choice(now, caller.can(PERMISSION)))
            }
            (copies::section(&caller, now)?)
        }))
}

fn choice(now: Supply, allowed: bool) -> Html {
    if !allowed {
        return ui::note(
            Tone::Info,
            "",
            "Quien administra la instalación elige de dónde salen los datos.",
        );
    }
    let offered = [Supply::Live, Supply::Sample, Supply::Off];
    let choices: Vec<_> = offered
        .into_iter()
        .chain((now == Supply::Full).then_some(Supply::Full))
        .map(|supply| ui::Choice::new(supply.as_str(), supply.label()).hint(supply.meaning()))
        .collect();
    html! {
        section {
            (ui::form("/datos", html! {
                (ui::radios("modo", "De dónde salen los datos", &choices, now.as_str()))
                p.muted {
                    "En vivo, lo que escribas en una búsqueda viaja a la fuente oficial, por ejemplo el NIT de una empresa. Tus casos y tus notas no salen de aquí."
                }
                (ui::submit("Usar estos datos"))
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    modo: Supply,
    /// Chosen on the first page, where the person wants to stay.
    #[serde(default)]
    inicio: bool,
}
unchecked!(Chosen);

async fn choose(caller: Caller, Form(_, form): Form<Chosen>) -> Out<Response> {
    caller.require(PERMISSION)?;
    // A page cannot start complete copies. That takes the command line of the computer.
    if form.modo == Supply::Full && caller.get::<Arc<Supplier>>().now() != Supply::Full {
        return Err(traza_net::Net::locked().into());
    }
    caller.write(|tx| supply::choose(tx, form.modo))?;
    Supplier::apply(&caller.app)?;
    Ok(redirect_with(if form.inicio { "/" } else { "/datos" }, form.modo.label()))
}
