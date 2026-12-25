//! What someone sees the first time the provider confirms who they are: the workspaces that let
//! them in, a new one to name, or whom to ask for an invitation.

use http::HeaderMap;
use serde::Deserialize;
use traza_db::Actor;
use traza_kit::{Kind, Result, unchecked};
use traza_web::{
    Form, Html, Out, Page, Response, Routes, Shared,
    axum::{extract::State, response::IntoResponse},
    html, redirect,
    ui::{self, Section},
    viewer,
};

use crate::{
    api::{arrive, trace},
    billing::Billing,
    login::{self, Arrival, Motive},
    members::Member,
    plan::{plans, term},
    session::Jar,
    workspace::{self, Open},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/empezar", start).form("/empezar", open).form("/empezar/elegir", choose)
}

/// The attempt of this browser no longer exists: it ended, or it belongs to another one.
fn again() -> Response {
    redirect(format!("/entrar?motivo={}", Motive::Again))
}

async fn start(State(app): State<Shared>, headers: HeaderMap) -> Out<Response> {
    let Some(secret) = Jar::SignIn.read(&app.cfg.origin, &headers) else {
        return Ok(if viewer().is_some() { redirect("/") } else { again() });
    };
    let found = app.db.read(&Actor::public(&trace()), |tx| {
        let (confirmed, places) = login::choosing(tx, &secret)?;
        let names = places.iter().map(|place| workspace::name(tx, &place.tenant_id));
        let names = names.collect::<Result<Vec<_>>>()?;
        let owner = workspace::owned(tx, &confirmed.identity)?.is_some();
        let untried = term::untried(tx, &app.pepper, &confirmed.identity)?;
        Ok((confirmed.identity, places, names, owner, untried))
    });
    let (identity, places, names, owner, untried) = match found {
        Err(error) if error.kind() == Kind::Unauthorized => return Ok(again()),
        found => found?,
    };
    let opens = app.find::<Billing>().is_some() && !owner;
    let naming = || naming(identity.name.as_deref(), untried);
    let page = match (places.is_empty(), opens) {
        (false, _) => page("¿A cuál espacio entras?")
            .lead(format!("La cuenta {} trabaja en varios. Puedes cambiar después desde Equipo.", identity.email))
            .body(html! {
                (choices(&places, &names))
                @if opens { div.narrow { (ui::more("Crear un espacio nuevo", naming())) } }
            }),
        (true, true) => page("Ponle nombre a tu espacio")
            .lead(format!("Entraste con {}. Desde aquí invitas a tu equipo y guardas el trabajo.", identity.email))
            .body(naming()),
        (true, false) => page("Falta una invitación")
            .lead(format!("La cuenta {} todavía no pertenece a ningún espacio.", identity.email))
            .body(html! {
                div.stack.narrow {
                    p { "Pide a quien administra el espacio de tu equipo que invite a ese correo. Te llegará un enlace para entrar." }
                    p { "Si te invitaron con otro correo, entra con esa cuenta." }
                    div.row { (ui::main_btn("/entrar", "Usar otra cuenta o una invitación")) }
                }
            }),
    };
    Ok(page.into_response())
}

fn page(title: &str) -> Page {
    Page::new(title, Section::None).plain()
}

fn choices(places: &[Member], names: &[String]) -> Html {
    html! {
        ul.items.narrow {
            @for (place, name) in places.iter().zip(names) {
                li {
                    div { h2 { (name) } div.meta { span { (place.role.label()) } } }
                    div.aside {
                        (ui::form("/empezar/elegir", html! {
                            (ui::hidden("espacio", &place.tenant_id))
                            button.btn type="submit" aria-label=(format!("Entrar a {name}")) { "Entrar" }
                        }))
                    }
                }
            }
        }
    }
}

fn naming(name: Option<&str>, untried: bool) -> Html {
    let (trial, days) = plans().trial();
    ui::form(
        "/empezar",
        html! {
            (ui::text("workspace", "Nombre del espacio").max(120).autocomplete("organization")
                .hint("Lo ve todo tu equipo. Suele ser el nombre de la empresa."))
            (ui::text("name", "Tu nombre").maybe(name).max(120).autocomplete("name")
                .hint("Aparece junto a lo que hagas."))
            (consent())
            (ui::submit("Crear el espacio"))
            @if untried { p { "Empiezas con " (days) " días del plan " (trial.name) ". No pedimos tarjeta." } }
            @else { p { "Ya usaste los días de prueba con esta cuenta. Crear el espacio no cuesta nada, y eliges un plan cuando quieras guardar trabajo en él." } }
        },
    )
}

fn consent() -> Html {
    html! {
        fieldset {
            label.option {
                input type="checkbox" name="terms" value="true" required;
                span {
                    "Acepto los " a href="/terminos" target="_blank" { "términos" }
                    " y autorizo el tratamiento de mis datos según la "
                    a href="/privacidad" target="_blank" { "política de privacidad" } "."
                }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Choose {
    espacio: String,
}
unchecked!(Choose);

async fn choose(
    State(app): State<Shared>,
    headers: HeaderMap,
    Form(_, form): Form<Choose>,
) -> Out<Response> {
    finish(&app, &headers, |tx, secret, earlier| login::choose(tx, secret, &form.espacio, earlier))
}

async fn open(
    State(app): State<Shared>,
    headers: HeaderMap,
    Form(_, form): Form<Open>,
) -> Out<Response> {
    // Only the hosted service lets people open workspaces on their own.
    app.find::<Billing>().ok_or_else(crate::billing::unavailable)?;
    finish(&app, &headers, |tx, secret, earlier| {
        login::open(tx, &app.pepper, secret, &form, earlier)
    })
}

fn finish(
    app: &Shared,
    headers: &HeaderMap,
    work: impl FnOnce(&traza_db::Tx, &str, Option<&str>) -> Result<Arrival>,
) -> Out<Response> {
    let origin = &app.cfg.origin;
    let Some(secret) = Jar::SignIn.read(origin, headers) else { return Ok(again()) };
    let earlier = Jar::Session.read(origin, headers);
    let arrival =
        app.db.write(&Actor::public(&trace()), |tx| work(tx, &secret, earlier.as_deref()));
    match arrival {
        Ok(arrival) => Ok(arrive(app, arrival)),
        Err(error) if error.is("OIDC_FLOW_INVALID") => Ok(again()),
        Err(error) => Err(error.into()),
    }
}
