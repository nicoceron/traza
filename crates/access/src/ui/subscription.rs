//! What the hosted service costs, where the subscription of this workspace stands, and the way
//! to pay for it or to cancel it.

use serde::Deserialize;
use traza_kit::{Result, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, Shared, Via,
    axum::{extract::State, response::IntoResponse},
    forms_to, html, redirect,
    ui::{self, Mark, Section, Tone},
    viewer,
};

use super::settings;
use crate::{
    billing::{Account, Billing, Standing, Status},
    checkout,
    oidc::Provider,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/suscripcion", show)
        .form("/suscripcion/pagar", pay)
        .form("/suscripcion/gestionar", manage)
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    /// Set when Polar sends someone back after paying.
    retorno: Option<u8>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Asked, Nothing);

const INCLUDES: [&str; 6] = [
    "Guardar casos con su evidencia, sus tareas y sus responsables",
    "Verificar empresas con las políticas de tu equipo",
    "Pedir documentos a proveedores y revisarlos",
    "Informes para descargar o compartir",
    "Todas las personas que necesites, cada una con su rol",
    "Claves para conectar otros programas",
];

async fn show(
    State(app): State<Shared>,
    caller: std::result::Result<Caller, traza_web::Fault>,
    Query(asked): Query<Asked>,
) -> Out<Response> {
    let caller = caller.ok();
    let billing = app.find::<Billing>();
    let alone = caller.as_ref().is_some_and(|caller| caller.viewer.via != Via::Session);
    let Some(billing) = billing.filter(|_| !alone) else { return Ok(included().into_response()) };
    let account = caller.as_ref().map(checkout::own_account).transpose()?;
    if matches!(account, Some(None)) {
        return Ok(covered().into_response());
    }
    let sells = billing.sells(false).await;
    // Whoever is inside comes for the state of their workspace, and a visitor for the offer.
    let (page, first, then) = match caller.zip(account.flatten()) {
        Some((caller, account)) => {
            let own = own(&caller, &account, sells, asked.retorno.is_some()).await?;
            (settings("Suscripción"), own, offer())
        }
        None => (Page::new("Suscripción", Section::Settings), offer(), visitor(&app, sells)),
    };
    let page = page
        .description("Traza para equipos cuesta 99 dólares al mes por organización.")
        .lead("Consultar es gratis. La suscripción es para guardar trabajo y hacerlo en equipo.")
        .body(html! {
            @if billing.cfg().sandbox { (ui::note(Tone::Info, "", "Este es un ambiente de prueba. Ningún pago es real.")) }
            div.split {
                div.stack { (first) }
                aside.stack { (then) }
            }
        });
    let page = page.into_response();
    Ok(match app.find::<Provider>() {
        Some(provider) => forms_to(page, &provider.site()),
        None => page,
    })
}

/// Installations that nobody charges for.
fn included() -> Page {
    settings("Esta instalación no necesita suscripción")
        .lead("Traza corre en un equipo de ustedes, así que todo está incluido y no hay nada que pagar.")
        .body(html! { div.row { (ui::main_btn("/", "Ir al inicio")) } })
}

/// Workspaces of the hosted service that its operator pays for.
fn covered() -> Page {
    settings("Suscripción").body(state(
        "Acceso completo",
        Mark::Full,
        html! {
            p { "Quien administra esta instalación se encarga del pago. Aquí no tienes nada que pagar." }
        },
    ))
}

fn offer() -> Html {
    html! {
        section {
            h2 { "Traza para equipos" }
            (ui::figures([("US$ 99", "al mes por organización")]))
            ul { @for item in INCLUDES { li { (item) } } }
            p { "Se renueva cada mes hasta que canceles. Polar cobra, muestra los impuestos antes de pagar y entrega el recibo. Traza no ve el número de tu tarjeta." }
        }
        section {
            h2 { "Lo que no incluye" }
            p { "Los datos son de las entidades que los publican y siguen siendo públicos. Traza no garantiza que estén completos ni al día. Comprueba en la fuente los plazos y los valores antes de presentar una oferta." }
            p { a href="/terminos" { "Términos, cancelaciones y devoluciones" } }
        }
    }
}

/// For someone who has not come in.
fn visitor(app: &Shared, sells: bool) -> Html {
    let provider = app.find::<Provider>().map_or("tu cuenta", |provider| provider.name());
    html! {
        section {
            h2 { "Empieza sin pagar" }
            p { "Entras con " (provider) ", le pones nombre a tu espacio y lo recorres. Pagas cuando quieras guardar trabajo." }
            @if !sells { p.muted { "Por ahora no se puede pagar. El espacio sí lo puedes abrir." } }
            (ui::form("/entrar", html! { (ui::hidden("crear", true)) (ui::submit("Crear un espacio")) }))
            p { a href="/entrar?volver=/suscripcion" { "Ya tengo una cuenta" } }
        }
    }
}

/// Where the workspace of the caller stands.
async fn own(caller: &Caller, account: &Account, sells: bool, returning: bool) -> Result<Html> {
    let manages = checkout::manages(caller, account);
    let billing = checkout::configured(caller)?;
    // Whoever is back from paying wants to know now, not what was true a minute ago.
    let standing = match billing.standing(&account.external, returning).await {
        Ok(standing) => standing,
        Err(_) => {
            return Ok(state(
                "No se pudo consultar",
                Mark::Due,
                html! {
                    p { "Polar no respondió. Si acabas de pagar, no pagues otra vez. Vuelve a mirar en unos minutos." }
                    div.row { (ui::btn("/suscripcion", "Volver a consultar")) }
                },
            ));
        }
    };
    Ok(if !manages {
        state(
            standing.status.label(),
            mark(&standing),
            html! {
                p { (term(&standing)) }
                p.muted { "Los pagos los gestiona quien abrió el espacio." }
            },
        )
    } else if returning && !standing.access {
        waiting()
    } else {
        state(
            standing.status.label(),
            mark(&standing),
            html! {
                p { (term(&standing)) }
                @if standing.status == Status::Inactive && sells {
                    (ui::form("/suscripcion/pagar", ui::submit("Suscribir este espacio")))
                    p.muted { "Pagas en la página de Polar y vuelves aquí." }
                } @else if standing.status == Status::Inactive {
                    p { "Por ahora no se puede pagar. Intenta más tarde." }
                }
                @if standing.portal {
                    (ui::form("/suscripcion/gestionar", html! {
                        div.row { button.btn type="submit" { "Pagos, recibos y cancelación" } }
                    }))
                }
            },
        )
    })
}

fn state(title: &str, mark: Mark, body: Html) -> Html {
    let name = viewer().map(|viewer| viewer.workspace).unwrap_or_default();
    html! {
        section id="estado" {
            h2 { (name) }
            p { strong { (ui::mark(mark, title)) } }
            (body)
        }
    }
}

const fn mark(standing: &Standing) -> Mark {
    match (standing.access, standing.canceling) {
        (true, false) => Mark::Full,
        (true, true) => Mark::Half,
        _ => Mark::Due,
    }
}

fn term(standing: &Standing) -> String {
    let end = standing.period_end.map(|end| time::date(end.local_date())).unwrap_or_default();
    match standing.status {
        Status::Active if standing.canceling => {
            format!("Ya no se renueva. Pueden guardar trabajo hasta el {end}.")
        }
        Status::Active => format!("Se renueva el {end}."),
        Status::PaymentRequired => {
            "El último pago no pasó. Actualiza la tarjeta para volver a guardar trabajo.".into()
        }
        Status::Inactive => {
            "Pueden consultar todo. Para guardar trabajo falta suscribir el espacio.".into()
        }
    }
}

/// Polar confirms a payment a few seconds after sending the person back.
fn waiting() -> Html {
    html! {
        section id="estado" data-poll="4000" {
            h2 { "Confirmando el pago" }
            p role="status" { "Polar está terminando de procesarlo. Esta parte se actualiza sola." }
            p { "No pagues otra vez. Si en unos minutos sigue igual, revisa tu correo o " a href="/suscripcion" { "consulta el estado" } "." }
        }
    }
}

async fn pay(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    Ok(redirect(checkout::checkout(&caller).await?))
}

async fn manage(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    Ok(redirect(checkout::portal(&caller).await?))
}
