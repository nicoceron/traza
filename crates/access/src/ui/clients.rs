//! The workspaces of other people, for whoever operates the hosted service.

use traza_kit::{Error, fmt, time};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice, Column, Mark, cell},
};

use super::{
    leaving::{Nothing, Typed, typed, waits},
    settings,
};
use crate::{
    billing::clients::{self, Client, Tally, TurnOn},
    leaving::{self, DAYS, day, receipt},
    plan::{
        plans,
        term::{Basis, State, Tier},
    },
    workspace,
};

const HERE: &str = "/ajustes/clientes";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .page("/ajustes/clientes/{tenant}", one)
        .form("/ajustes/clientes/{tenant}/encender", turn_on)
        .form("/ajustes/clientes/{tenant}/quitar", turn_off)
        .form("/ajustes/clientes/{tenant}/abrir", reopen)
        .form("/ajustes/clientes/{tenant}/borrar", erase)
        .form("/ajustes/clientes/{tenant}/detener", stop)
}

fn address(client: &Client) -> String {
    format!("{HERE}/{}", client.tenant)
}

/// The plan of a workspace, or the one it had.
fn plan(client: &Client) -> &str {
    match client.term.as_ref().map(|term| term.tier) {
        None if !client.charged => "Completo",
        None => "Ninguno",
        Some(Tier::Before) => "Precio de antes",
        Some(Tier::Plan(plan)) => &plan.name,
    }
}

fn standing(client: &Client) -> Html {
    let (mark, text) = match client.term.as_ref().filter(|_| client.alive) {
        _ if client.closed => (Mark::Stop, "Cerrado"),
        None if !client.charged => (Mark::Full, "Sin cobro"),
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
    let (clients, gone) = caller.read(|tx| Ok((clients::all(tx)?, receipt::kept(tx)?)))?;
    let page = settings("Clientes").lead(
        "Los espacios que abrió la gente y los que preparaste tú, con su plan y hasta cuándo lo tienen.",
    );
    if clients.is_empty() {
        let body = "Cuando alguien cree un espacio desde la página de planes, aparece aquí.";
        let none = ui::empty("Todavía no hay clientes", body, html! {});
        return Ok(page.body(html! { (none) (erased(&gone)) }));
    }
    let tally = Tally::of(&clients);
    let columns = ["Espacio", "Correo", "Plan", "Estado", "Hasta"].map(Column::new);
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
    let always = [
        (tally.paying, "pagan"),
        (tally.trying, "prueban"),
        (tally.late, "con pago pendiente"),
        (tally.reading, "solo leen"),
    ];
    let some = [(tally.free, "sin cobro"), (tally.closed, "cerrados")];
    let figures = always.into_iter().chain(some.into_iter().filter(|(count, _)| *count > 0));
    Ok(page.body(html! {
        (ui::figures(figures.map(|(count, label)| (fmt::int(count), label))))
        (table)
        (erased(&gone))
    }))
}

/// The proof of what was erased. Whose it was is only in the link that its people have.
fn erased(gone: &[receipt::Kept]) -> Html {
    if gone.is_empty() {
        return html! {};
    }
    let columns = ["Comprobante", "Se borró", "Copias hasta", "Huella SHA-256"].map(Column::new);
    html! {
        section {
            h2 { "Espacios borrados" }
            p { "Cuando alguien muestre un comprobante, compara su número y su huella con los de aquí." }
            (ui::table(columns.into_iter().chain([Column::num("Registros")]))
                .label("Espacios borrados")
                .rows(gone.iter().map(|one| vec![
                    cell(&one.number),
                    cell(time::moment(one.erased_at)),
                    cell(day(one.copies)),
                    cell(html! { code { (one.digest) } }),
                    ui::num(Some(fmt::int(one.records))),
                ])))
        }
    }
}

async fn one(caller: Caller, Path(tenant): Path<String>) -> Out<Page> {
    let (client, going) = caller.read(|tx| {
        let client = clients::find(tx, &tenant)?;
        let Some(one) = leaving::waiting(tx, &tenant)? else { return Ok((client, None)) };
        Ok((client, Some((leaving::who(tx, &tenant, &one.asked_by)?, one))))
    })?;
    let going = match &going {
        Some((who, one)) => {
            waits(&caller, one, who, true, &format!("{}/detener", address(&client)))?
        }
        None => on_request(&client),
    };
    let note = client.term.as_ref().and_then(|term| term.note.as_deref());
    Ok(settings(&client.name).crumb(HERE, "Clientes").body(html! {
        (ui::facts([
            ("Estado", standing(&client)),
            ("Plan", html! { (plan(&client)) }),
            ("Hasta", html! { (ends(&client)) }),
            (if client.charged { "Quién paga" } else { "Correo" }, html! { (client.email) }),
            ("Personas", html! { (fmt::int(client.people)) }),
            ("Abierto", html! { (time::date(client.since.local_date())) }),
        ]))
        @if let Some(note) = note { p { "Nota: " (note) } }
        @if client.closed { (closed(&client)) }
        @if client.charged { (by_invoice(&client)) }
        section { h2 { "Borrar el espacio" } (going) }
    }))
}

/// Nobody is left inside to open it again.
fn closed(client: &Client) -> Html {
    html! {
        section {
            h2 { "Abrirlo otra vez" }
            p { "Quien lo administra lo cerró. Al abrirlo vuelven a entrar las mismas personas, sin las claves ni los enlaces que tenían." }
            (ui::form(&format!("{}/abrir", address(client)), html! {
                div.row { button.btn type="submit" { "Abrir el espacio" } }
            }))
        }
    }
}

fn by_invoice(client: &Client) -> Html {
    let on = client.alive && client.term.as_ref().is_some_and(|term| term.basis == Basis::Invoice);
    let choices = plans().all.iter().map(|plan| Choice::new(&plan.id, &plan.name)).collect();
    html! {
        section {
            h2 { "Encender un plan con factura" }
            p { "Para quien paga por transferencia o tiene un acuerdo. Empieza hoy y no toca su tarjeta." }
            (ui::form(&format!("{}/encender", address(client)), html! {
                (ui::select("plan", "Plan", choices).value(&plans().trial().0.id))
                (ui::date("until", "Último día").hint("Ese día todavía cuenta."))
                (ui::text("note", "Número de la factura o motivo").min(3).max(200))
                (ui::submit("Encender el plan"))
            }))
        }
        @if on {
            section {
                h2 { "Quitar el plan" }
                p { "El espacio queda solo para leer desde hoy, salvo que tenga una suscripción con tarjeta." }
                (ui::form(&format!("{}/quitar", address(client)), html! {
                    div.row { button.btn.danger type="submit" { "Quitar el plan" } }
                }))
            }
        }
    }
}

/// For whoever cannot enter to ask for it themselves.
fn on_request(client: &Client) -> Html {
    html! {
        p {
            "Solo si lo pidió por escrito quien lo administra. Les llega un correo a todas las personas, pasan "
            (DAYS) " días y queda un comprobante."
        }
        (typed(&format!("{}/borrar", address(client)), &client.name, html! {}))
    }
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

async fn reopen(caller: Caller, Path(tenant): Path<String>, _: Form<Nothing>) -> Out<Response> {
    caller.write(|tx| workspace::reopen(tx, &tenant))?;
    Ok(redirect_with(format!("{HERE}/{tenant}"), "Listo. El espacio está abierto otra vez."))
}

async fn erase(
    caller: Caller,
    Path(tenant): Path<String>,
    Form(_, form): Form<Typed>,
) -> Out<Response> {
    let client = caller.read(|tx| clients::find(tx, &tenant))?;
    if let Some(one) = leaving::obstacles(&caller, &client.tenant, true).await?.into_iter().next() {
        return Err(Error::conflict("WORKSPACE_NOT_READY", one.text).into());
    }
    caller.write(|tx| {
        clients::find(tx, &tenant)?;
        leaving::ask(&caller, tx, &tenant, &form.name)
    })?;
    Ok(redirect_with(address(&client), "Listo. Ya empezaron los días de aviso."))
}

async fn stop(caller: Caller, Path(tenant): Path<String>, _: Form<Nothing>) -> Out<Response> {
    let client = caller.write(|tx| {
        let client = clients::find(tx, &tenant)?;
        leaving::stop(&caller, tx, &tenant)?;
        Ok(client)
    })?;
    Ok(redirect_with(address(&client), "Listo. El espacio ya no se borra."))
}
