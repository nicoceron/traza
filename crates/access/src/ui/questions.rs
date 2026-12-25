//! What people ask before they pay, and what they get without paying.

use traza_kit::fmt;
use traza_mail::mailer;
use traza_web::{App, Html, html, ui::more};

use super::plans::dollars;
use crate::{operator::operator, plan::plans};

/// What anybody can use without a plan.
pub(super) fn free(app: &App) -> Html {
    let free = &plans().free;
    let mailed = if mailer(app).is_some() { " por correo" } else { "" };
    html! {
        section {
            h2 { "Gratis" }
            p {
                "Sin cuenta puedes ver y descargar " (fmt::int(free.rows))
                " filas de cada búsqueda, y consultar la página de cada entidad con sus últimos doce meses."
            }
            p {
                "Con una cuenta sin plan puedes seguir " (fmt::count(free.watched, "entidad", "entidades"))
                (mailed) " y leer todo lo que ya tenías guardado."
            }
        }
    }
}

/// For whoever needs more than the largest plan.
pub(super) fn custom(app: &App) -> Html {
    let Some(operator) = operator(app) else { return html! {} };
    let write = format!("mailto:{}?subject=Traza%20a%20la%20medida", operator.support);
    html! {
        section {
            h2 { "A la medida" }
            p {
                "Si necesitas más volumen o quieres Traza en tus propios servidores, "
                a href=(write) { "escríbenos" } ". Es un contrato anual"
                @if let Some(from) = plans().custom_usd_year { ", desde " (dollars(from)) " al año" }
                "."
            }
        }
    }
}

pub(super) fn questions(app: &App) -> Html {
    let mailed = if mailer(app).is_some() { "Te avisamos por correo" } else { "Traza te avisa" };
    html! {
        div {
            (paying())
            (more("¿Cómo calculan los días de pago?", html! {
                p { "Contamos los días entre la fecha en que la entidad recibió la factura y la fecha de pago que registró en SECOP II. Usamos solo contratos con empresas. También te decimos cuántas facturas no tienen fecha, y si hay muy pocas no damos una cifra." }
            }))
            (more("¿Qué tan al día están los datos?", html! {
                p { "Depende de quien los publica. SECOP II cambia casi todos los días. Otras fuentes cambian cada mes o cada trimestre. Por eso cada respuesta muestra su fecha." }
            }))
            (more("¿Qué pasa si llego a un límite?", html! {
                p { (mailed) " cuando llegas al 80 %. Al llegar al 100 % puedes esperar al mes siguiente o cambiar de plan. No borramos nada y no te cobramos de más." }
            }))
            (more("¿Me sirve para SAGRILAFT o PTEE?", html! {
                p { "Te sirve para guardar qué consultaste, cuándo y qué decidiste. No reemplaza a tu oficial de cumplimiento, tu manual ni las demás listas que debes consultar." }
            }))
            (more("¿Puedo usar los datos en mis informes o en mis sistemas?", html! {
                p {
                    "Sí. Casi todas las tablas tienen la licencia Creative Commons Atribución Compartir Igual 4.0. Puedes usarlas en tu trabajo si citas la fuente. Si entregas a otros una versión modificada, debe llevar la misma licencia. "
                    a href="/terminos#fuentes" { "Fuentes y licencias" }
                }
            }))
            (more("¿Quién ve lo que guardo?", html! {
                p {
                    "Las personas que invites, según el permiso que les des. No lo vendemos ni se lo mostramos a otros clientes. "
                    a href="/seguridad" { "Cómo cuidamos lo que guardas" }
                }
            }))
        }
    }
}

fn paying() -> Html {
    let (trial, days) = plans().trial();
    let (_, before) = plans().before();
    html! {
        (more("¿Puedo probar antes de pagar?", html! {
            p { "Sí. Tienes " (days) " días del plan " (trial.name) " y no pedimos tarjeta. Si después no eliges un plan, puedes seguir leyendo todo lo que guardaste." }
        }))
        (more("¿Cómo pago?", html! {
            p {
                @if plans().pesos { "En pesos, con factura electrónica, o en dólares con tarjeta. " }
                @else { "En dólares, con tarjeta. " }
                "Puedes pagar por mes o por año. Cobra Polar, que muestra los impuestos antes de pagar y entrega el recibo. Traza no ve el número de tu tarjeta."
            }
        }))
        (more("¿Puedo cancelar?", html! {
            p {
                "Sí, desde tu cuenta. Usas el plan hasta el final del período que pagaste. Después puedes leer lo que guardaste, descargarlo todo en un archivo y pedir que lo borremos. "
                a href="/terminos" { "Términos, cancelaciones y devoluciones" }
            }
        }))
        (more("¿Qué pasa si ya era cliente?", html! {
            p { "Conservas tu precio de " (dollars(before)) " al mes y todo lo que tienes, sin límites." }
        }))
    }
}
