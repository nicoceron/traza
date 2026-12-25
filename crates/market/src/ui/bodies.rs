//! Every public body by its name, for whoever already knows which one they are going to sell to.

use serde::Deserialize;
use traza_kit::{Kind, Str, fmt, unchecked};
use traza_net::Evidence;
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{self, Cell, Column, Section, Tone, cell, num},
};

use super::{
    buyers::paces,
    files::cut,
    front,
    parts::{MAIN, notice, page_of, sourced, unread, within},
    payments::{cell_of, method, summary},
};
use crate::{
    buyers::named::{Found, Named, named},
    called::written,
    payments::{self, Board, Entry},
};

/// Bodies that the page shows before anybody asks for one.
const FIRST: usize = 20;

pub(super) fn routes() -> Routes {
    Routes::new().open("/entidades", page)
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
struct Address {
    q: Str<0, 120>,
    pagina: Option<usize>,
}
unchecked!(Address);

/// The line that looks for a body by its name, for this page and for the first one.
pub fn search_line(value: &str) -> Html {
    html! {
        form.stack.tight method="get" action="/entidades" role="search" aria-label="Entidades públicas" {
            div.field {
                label for="entidad" { "Nombre o NIT de la entidad" }
                div.search {
                    input type="search" id="entidad" name="q" value=(value) maxlength="120"
                        placeholder="Alcaldía, hospital, universidad" autocomplete="off" required;
                    button.btn.main type="submit" { "Buscar" }
                }
            }
        }
    }
}

async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Page> {
    caller.require("entity:read")?;
    if address.q.trim().is_empty() {
        return Ok(start(&caller, html! {}));
    }
    let (app, text) = (caller.app.clone(), address.q.trim().to_owned());
    let found = match within(MAIN, async move { named(&app, &text).await }).await {
        Err(error) if error.kind() == Kind::Validation => {
            let help = notice(Tone::Warn, "Escribe algo más preciso", error.message());
            return Ok(start(&caller, help));
        }
        found => found,
    };
    let page = Page::new(format!("Entidades con «{}»", address.q.trim()), Section::Buyers)
        .crumb("/entidades", "Entidades");
    let found = match found {
        Ok(found) => found,
        Err(error) => {
            return Ok(page.body(html! {
                (search_line(&address.q))
                (unread(&error, "los contratos de SECOP II"))
            }));
        }
    };
    let (list, read) = list(&caller, &address, &found).await;
    let body = html! { (search_line(&address.q)) (list) };
    Ok(sourced(page, caller.get(), std::iter::once(&found.evidence).chain(&read), body))
}

async fn list(caller: &Caller, address: &Address, found: &Found) -> (Html, Vec<Evidence>) {
    if found.bodies.is_empty() {
        let empty = ui::empty(
            "Ninguna entidad se llama así en SECOP II",
            "Prueba con menos palabras o con su NIT. Las que solo publican en SECOP I no aparecen aquí.",
            html! {},
        );
        return (empty, Vec::new());
    }
    let (shown, page, pages) = page_of(&found.bodies, address.pagina);
    let keys = shown.iter().map(|body| body.key.clone()).collect();
    let paces = paces(&caller.app, keys).await;
    let mut columns = vec![Column::new("Entidad"), Column::num("Contratos")];
    if paces.is_some() {
        columns.insert(1, Column::new("Paga la mitad en"));
    }
    let row = |body: &Named| {
        let mut row = vec![
            who(&body.key, &body.name, body.place.as_deref()),
            num(Some(fmt::int(body.contracts))),
        ];
        if let Some((paces, _)) = &paces {
            row.insert(1, cell_of(&body.key, &body.name, paces.get(&body.key)));
        }
        row
    };
    let count = found.bodies.len();
    let more = if found.evidence.complete { "" } else { ". Hay más, agrega otra palabra" };
    let list = html! {
        section {
            h2.sr { "Entidades" }
            p { (fmt::count(count as u64, "entidad", "entidades")) (more) "." }
            (ui::table(columns).label("Entidades").rows(shown.iter().map(row)))
            (ui::pager_for(page, pages))
            @if let Some(free) = cut(count) {
                p { "Sin un plan ves las primeras " (fmt::int(free as u64)) ". " a href="/planes" { "Ver los planes" } }
            }
        }
    };
    (list, paces.map(|(_, read)| read).unwrap_or_default())
}

fn who(key: &str, name: &str, place: Option<&str>) -> Cell {
    cell(html! {
        a href=(front::href(key, name)) { (written(name)) }
        @if let Some(place) = place { small { (place) } }
    })
}

/// What all of them take together, and the ones that pay most invoices.
fn start(caller: &Caller, help: Html) -> Page {
    let page = Page::new("Cuánto tardan en pagar las entidades públicas", Section::Buyers)
        .canonical("/entidades")
        .description(
            "Busca una alcaldía, un hospital o cualquier entidad pública de Colombia y mira cuántos días tarda en pagar sus facturas.",
        );
    let Ok(Some(board)) = payments::board(&caller.app) else {
        return page
            .lead("Escribe el nombre de una alcaldía, un hospital o cualquier otra entidad y mira cuánto tarda en pagar, qué compra y cuántas ofertas recibe.")
            .body(html! { (help) (search_line("")) });
    };
    let body = html! {
        (help)
        (search_line(""))
        (most(&board))
        (ui::more("Cómo se cuentan los días", method()))
    };
    sourced(page.lead(summary(&board)), caller.get(), &board.evidence, body)
}

fn most(board: &Board) -> Html {
    let mut most: Vec<&Entry> = board.entries.iter().collect();
    most.sort_by_key(|entry| std::cmp::Reverse(entry.pace.paid()));
    let columns =
        [Column::new("Entidad"), Column::new("Paga la mitad en"), Column::num("Facturas pagadas")];
    let row = |entry: &&Entry| {
        vec![
            who(&entry.key, &entry.name, entry.place.as_deref()),
            cell_of(&entry.key, &entry.name, Some(&entry.pace)),
            num(Some(fmt::int(entry.pace.paid()))),
        ]
    };
    html! {
        section {
            h2 { "Las que más facturas pagaron" }
            (ui::table(columns).label("Las que más facturas pagaron").rows(most.iter().take(FIRST).map(row)))
            p { a href="/customers/pagos" { "Compararlas todas" } }
        }
    }
}
