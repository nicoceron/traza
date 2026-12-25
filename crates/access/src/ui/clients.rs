//! The workspaces that pay for themselves, for whoever operates the hosted service.

use serde::Deserialize;
use traza_kit::{fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice, Column, Mark, cell},
};

use super::settings;
use crate::{
    billing::clients::{self, Client, Tally, TurnOn},
    plan::{
        plans,
        term::{Basis, State, Tier},
    },
};

const HERE: &str = "/ajustes/clientes";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .page("/ajustes/clientes/{tenant}", one)
        .form("/ajustes/clientes/{tenant}/encender", turn_on)
        .form("/ajustes/clientes/{tenant}/quitar", turn_off)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

fn address(client: &Client) -> String {
    format!("{HERE}/{}", client.tenant)
}

/// The plan of a workspace, or the one it had.
fn plan(client: &Client) -> &str {
    match client.term.as_ref().map(|term| term.tier) {
        None => "Ninguno",
        Some(Tier::Before) => "Precio de antes",
        Some(Tier::Plan(plan)) => &plan.name,
    }
}

fn standing(client: &Client) -> Html {
    let (mark, text) = match client.term.as_ref().filter(|_| client.alive) {
        None => (Mark::Open, "Solo lee"),
        Some(term) if term.state == State::Late => (Mark::Due, "Pago pendiente"),
        Some(term) if term.basis == Basis::Trial => (Mark::Half, "En prueba"),
        Some(term) if term.canceling => (Mark::Half, "No se renueva"),
        Some(term) if term.basis == Basis::Invoice => (Mark::Full, "Con factura"),
        Some(_) => (Mark::Full, "Con tarjeta"),
    };
    ui::mark(mark, text)
}

fn ends(client: &Client) -> String {
    let term = client.term.as_ref();
    term.map(|term| time::date(term.ends.local_date())).unwrap_or_default()
}

async fn list(caller: Caller) -> Out<Page> {
    let clients = caller.read(clients::all)?;
    let page = settings("Clientes").lead(
        "Los espacios que alguien abrió por su cuenta, con su plan y hasta cuándo lo tienen.",
    );
    if clients.is_empty() {
        let body = "Cuando alguien cree un espacio desde la página de planes, aparece aquí.";
        return Ok(page.body(ui::empty("Todavía no hay clientes", body, html! {})));
    }
    let tally = Tally::of(&clients);
    let columns = ["Espacio", "Quién paga", "Plan", "Estado", "Hasta"].map(Column::new);
    let table = ui::table(columns.into_iter().chain([Column::num("Personas")]))
        .label("Clientes")
        .rows(clients.iter().map(|client| {
            vec![
                cell(html! { a href=(address(client)) { (client.name) } }),
                cell(&client.email),
                cell(plan(client)),
                cell(standing(client)),
                cell(ends(client)),
                ui::num(Some(fmt::int(client.people))),
            ]
        }));
    Ok(page.body(html! {
        (ui::figures([
            (fmt::int(tally.paying), "pagan"),
            (fmt::int(tally.trying), "prueban"),
            (fmt::int(tally.late), "con pago pendiente"),
            (fmt::int(tally.reading), "solo leen"),
        ]))
        (table)
    }))
}

async fn one(caller: Caller, Path(tenant): Path<String>) -> Out<Page> {
    let client = caller.read(|tx| clients::find(tx, &tenant))?;
    let by_hand =
        client.alive && client.term.as_ref().is_some_and(|term| term.basis == Basis::Invoice);
    let note = client.term.as_ref().and_then(|term| term.note.as_deref());
    let choices = plans().all.iter().map(|plan| Choice::new(&plan.id, &plan.name)).collect();
    Ok(settings(&client.name).crumb(HERE, "Clientes").body(html! {
        (ui::facts([
            ("Estado", standing(&client)),
            ("Plan", html! { (plan(&client)) }),
            ("Hasta", html! { (ends(&client)) }),
            ("Quién paga", html! { (client.email) }),
            ("Personas", html! { (fmt::int(client.people)) }),
            ("Abierto", html! { (time::date(client.since.local_date())) }),
        ]))
        @if let Some(note) = note { p { "Nota: " (note) } }
        section {
            h2 { "Encender un plan con factura" }
            p { "Para quien paga por transferencia o tiene un acuerdo. Empieza hoy y no toca su tarjeta." }
            (ui::form(&format!("{}/encender", address(&client)), html! {
                (ui::select("plan", "Plan", choices).value(&plans().trial().0.id))
                (ui::date("until", "Último día").hint("Ese día todavía cuenta."))
                (ui::text("note", "Número de la factura o motivo").min(3).max(200))
                (ui::submit("Encender el plan"))
            }))
        }
        @if by_hand {
            section {
                h2 { "Quitar el plan" }
                p { "El espacio queda solo para leer desde hoy, salvo que tenga una suscripción con tarjeta." }
                (ui::form(&format!("{}/quitar", address(&client)), html! {
                    div.row { button.btn.danger type="submit" { "Quitar el plan" } }
                }))
            }
        }
    }))
}

async fn turn_on(
    caller: Caller,
    Path(tenant): Path<String>,
    Form(_, form): Form<TurnOn>,
) -> Out<Response> {
    caller.write(|tx| clients::turn_on(tx, &tenant, &form))?;
    Ok(redirect_with(format!("{HERE}/{tenant}"), "Listo. El plan ya está encendido."))
}

async fn turn_off(caller: Caller, Path(tenant): Path<String>, _: Form<Nothing>) -> Out<Response> {
    caller.write(|tx| clients::turn_off(tx, &tenant))?;
    Ok(redirect_with(format!("{HERE}/{tenant}"), "Listo. El plan se quitó."))
}
