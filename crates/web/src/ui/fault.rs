//! The page of a request that failed.

use axum::response::{IntoResponse, Response};
use http::StatusCode;
use maud::html;
use traza_kit::{Error, Kind};

use super::{
    page::{Page, Section},
    shell::link_with,
};
use crate::viewer;

/// Says what went wrong and what to do next.
pub fn fault_page(error: &Error, trace: &str) -> Response {
    let paid = error.code().starts_with("PLAN_") || error.is("SUBSCRIPTION_REQUIRED");
    // A visitor has no search box, no help page and no data to turn on.
    let inside = viewer().is_some();
    let (title, next) = match error.kind() {
        _ if paid && !inside => ("Esto viene con un plan", "Puedes probarlo sin dar una tarjeta."),
        _ if paid => ("El plan no alcanza para esto", "Lo que ya guardaron sigue como estaba."),
        Kind::NotFound if !inside => ("No está aquí", "Revisa la dirección o empieza de nuevo."),
        Kind::NotFound => ("No está aquí", "Revisa la dirección o búscalo arriba."),
        Kind::Forbidden => {
            ("No tienes acceso", "Pide a quien administra el espacio que cambie tu rol.")
        }
        Kind::Unauthorized => ("Tu sesión terminó", "Entra de nuevo para continuar."),
        Kind::RateLimited => ("Vas muy rápido", "Espera un momento y vuelve a intentarlo."),
        Kind::Unavailable => {
            ("No está disponible en este momento", "Intenta de nuevo en unos minutos.")
        }
        Kind::Conflict => {
            ("Esto cambió mientras lo veías", "Vuelve atrás y abre la versión actual.")
        }
        Kind::Validation | Kind::Invalid | Kind::Policy | Kind::TooLarge | Kind::MediaType => {
            ("Falta corregir algo", "Vuelve atrás. Lo que escribiste sigue en el formulario.")
        }
        Kind::Internal | Kind::Integrity => (
            "Algo falló en Traza",
            "Intenta de nuevo. Si vuelve a pasar, pide ayuda con este error.",
        ),
    };
    let reference = matches!(error.kind(), Kind::Internal | Kind::Integrity);
    Page::new(title, Section::None)
        .status(StatusCode::from_u16(error.status()).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR))
        .lead(error.message())
        .body(html! {
            div.stack {
                p { (next) }
                @if let Some(field) = error.field() { p.muted { "Campo " code { (field) } } }
                @if reference { p.muted { "Referencia " code { (trace) } } }
                div.row {
                    a.btn.main href="/" { "Ir al inicio" }
                    @if paid { a.btn href=(if inside { "/suscripcion" } else { "/planes" }) { "Ver los planes" } }
                    @if inside {
                        @if reference { a.btn href=(link_with("/support/nueva", "traza", trace)) { "Pedir ayuda con este error" } }
                        @if error.is("LIVE_DATA_OFF") { a.btn href="/datos" { "Encender consultas en vivo" } }
                        @else if error.kind() == Kind::Unavailable { a.btn href="/support" { "Ver el estado de Traza" } }
                    }
                }
            }
        })
        .into_response()
}
