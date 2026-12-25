//! How Traza takes care of what people keep in it. Everything here is something that the program
//! does, or something that whoever runs the service wrote in `operator.toml`.

use traza_db::COPY_DAYS;
use traza_kit::fmt;
use traza_mail::mailer;
use traza_web::{App, Html, Page, Routes, Shared, axum::extract::State, html, ui::Section};

use super::{legal::outside, sells};
use crate::{
    leaving::DAYS,
    mailed::MINUTES,
    oidc::Provider,
    operator::{Operator, operator},
    session::HOURS,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/seguridad", show)
}

async fn show(State(app): State<Shared>) -> Page {
    let lead = "Quién puede entrar, quién ve lo que guardas y qué pasa con las copias.";
    Page::new("Seguridad", Section::None)
        .lead(lead)
        .description("Cómo cuida Traza el trabajo de tu equipo. Quién entra, quién lo ve, cómo se guarda y cómo avisarnos de un problema.")
        .canonical("/seguridad")
        .body(html! {
            article.stack.sections.narrow {
                (entering(&app))
                (seeing())
                (keeping(&app))
                (leaving(&app))
                (trouble(operator(&app)))
                (not_yet())
            }
        })
}

fn entering(app: &App) -> Html {
    let provider = app.find::<Provider>().map(Provider::name);
    let mails = mailer(app).is_some();
    html! {
        section {
            h2 { "Quién puede entrar" }
            p {
                "Traza no usa contraseñas, así que nadie puede robarlas ni adivinarlas."
                @match (provider, mails) {
                    (Some(name), true) => { " Entras con tu cuenta de " (name) " o con un enlace que llega a tu correo, sirve una sola vez y vence en " (MINUTES) " minutos." }
                    (Some(name), false) => { " Entras con tu cuenta de " (name) "." }
                    (None, true) => { " Entras con un enlace que llega a tu correo, sirve una sola vez y vence en " (MINUTES) " minutos." }
                    (None, false) => { " Cada persona entra con un enlace propio que sirve una sola vez." }
                }
            }
            p { "Cada sesión dura " (HOURS) " horas, aunque la estés usando. Si pierdes un equipo, cierras todas tus sesiones desde cualquier otro." }
        }
    }
}

fn seeing() -> Html {
    html! {
        section {
            h2 { "Quién ve lo que guardas" }
            ul {
                li { "Lo ven las personas que invitas, cada una según el permiso que le das. Si cambias o quitas un permiso, el cambio vale desde ese momento." }
                li { "Lo de un cliente nunca aparece en el espacio de otro. Cada consulta a la base de datos lleva escrito para qué espacio es." }
                li { "Queda anotado quién hizo cada cosa y cuándo. Cada anotación lleva la huella de la anterior, y borrar o cambiar una se nota." }
                li { "Un informe solo se comparte con quien tú decidas, por el tiempo que elijas, y puedes retirarlo." }
            }
        }
    }
}

fn keeping(app: &App) -> Html {
    let place = operator(app).and_then(|operator| operator.place.as_deref());
    html! {
        section {
            h2 { "Cómo se guarda" }
            ul {
                @if let Some(place) = place { li { "Los datos están en " (place) "." } }
                @if app.cfg.origin.scheme() == "https" { li { "Todo viaja cifrado entre tu navegador y Traza." } }
                li { "De las claves para otros programas y de los enlaces para entrar guardamos solo una huella. Con ella no se puede entrar." }
                li { "Las claves de otros servicios que escribes en Traza se guardan cifradas." }
                li { "Cada archivo que subes espera en cuarentena hasta que se revisa. Lo lee un programa aparte, que no puede escribir y tiene el tiempo y la memoria limitados." }
                li { "Traza hace una copia de la base de datos cada día y la conserva " (COPY_DAYS) " días. Si borras un documento, su archivo y su texto se borran en el momento, y de las copias desaparecen a los " (COPY_DAYS) " días." }
                @if sells(app) {
                    li { "Puedes descargar todo tu espacio en un archivo que se abre sin Traza, y pedir que lo borremos. Pasan " (DAYS) " días por si fue un error, y te queda un comprobante." }
                }
            }
        }
    }
}

fn leaving(app: &App) -> Html {
    html! {
        section {
            h2 { "Qué sale de Traza" }
            p { "Para responderte, Traza le pregunta a las fuentes oficiales que están en su lista, y a ninguna otra dirección. Recibe de ellas datos publicados y no les dice quién pregunta." }
            p {
                "Los demás servicios que participan están en la " a href="/privacidad#proveedores" { "política de privacidad" }
                ", con lo que recibe cada uno."
                @if sells(app) { " Polar cobra los planes, y Traza no ve el número de tu tarjeta." }
            }
        }
    }
}

fn trouble(operator: Option<&Operator>) -> Html {
    html! {
        section {
            h2 { "Si encuentras un problema" }
            @match operator {
                Some(operator) => {
                    p {
                        "Escribe a " a href=(format!("mailto:{}?subject=Seguridad%20Traza", operator.support)) { (operator.support) }
                        " con lo que viste y cómo repetirlo. No abras datos de otras personas para demostrarlo. Te respondemos aunque resulte no ser nada."
                    }
                    @if let Some(hours) = operator.incident_hours {
                        p { "Si un problema toca lo que guardas, te lo contamos en menos de " (fmt::count(hours, "hora", "horas")) " desde que lo sepamos, con lo que pasó y lo que hicimos." }
                    }
                    @if let Some(agreement) = &operator.agreement {
                        p { "Si tu empresa necesita firmar un acuerdo sobre el tratamiento de datos, " (outside(agreement, "aquí está listo para firmar")) "." }
                    }
                }
                None => p { "Avísale a quien administra esta instalación, con lo que viste y cómo repetirlo." }
            }
        }
    }
}

/// What nobody should believe that Traza has.
fn not_yet() -> Html {
    html! {
        section {
            h2 { "Qué no prometemos todavía" }
            p { "Traza no tiene una certificación de seguridad ni una cifra de disponibilidad. Cuando tengamos meses suficientes medidos, la publicaremos aquí." }
        }
    }
}
