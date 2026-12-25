//! A new notice: which program hears about what, and the secret that it keeps.

use serde::Deserialize;
use traza_access::{plan, ui::once};
use traza_cases::Cases;
use traza_kit::{Str, unchecked};
use traza_web::{
    Caller, Form, Out, Page, Query, Response,
    axum::response::IntoResponse as _,
    html, options,
    ui::{self, Choice},
};

use super::{HERE, place, settings, target};
use crate::{
    portfolio::Short,
    ui::button,
    webhook::{
        MANAGE, Topic,
        address::Courier,
        rule,
        subscription::{self, Create},
    },
};

/// Value of the list of addresses for one that is not there yet.
const OTHER: &str = "otra";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct About {
    caso: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct New {
    title: Short,
    topic: Topic,
    /// One case, or every one of them.
    case: Option<Short>,
    address: Str<1, 64>,
    url: Option<Str<1, 2048>>,
}
unchecked!(About, New);

pub(super) async fn new(caller: Caller, Query(about): Query<About>) -> Out<Page> {
    caller.require(MANAGE)?;
    let (cases, courier) = (caller.get::<Cases>(), caller.get::<Courier>());
    let (addresses, work) = caller.read(|tx| {
        plan::notices(tx)?;
        let work = about.caso.as_deref().map(|case| cases.get(tx, case, None)).transpose()?;
        Ok((courier.addresses(tx)?, work))
    })?;
    let mut choices: Vec<Choice> = addresses
        .iter()
        .map(|address| Choice::new(&address.key, target(&address.key, &addresses)))
        .collect();
    choices.push(Choice::new(OTHER, "Otra dirección"));
    let one = work.as_ref().map(|work| Choice::new(&*work.case_id, format!("Solo {}", work.title)));
    let every = Choice::new("", "Todos los casos, también los que crees después");
    Ok(settings("Crear un aviso")
        .crumb(HERE, "Avisos automáticos")
        .lead("El mensaje lleva códigos y fechas. Lo que dice el caso se queda en Traza.")
        .body(ui::form(HERE, html! {
            div.fields.narrow {
                (ui::text("title", "Para qué programa es").max(160).placeholder("Contabilidad"))
                (ui::radios("topic", "Cuándo avisar", &options!(Topic), Topic::Change.as_str()))
                @if let Some(one) = one {
                    (ui::radios("case", "De qué casos", &[one.clone(), every], &one.value))
                } @else {
                    p { "Avisa de todos los casos, también de los que crees después. Para avisar de uno solo, empieza desde sus verificaciones." }
                }
                (ui::select("address", "A dónde llega", choices).value(OTHER))
                (ui::when("address", &[OTHER], html! {
                    (ui::url_field("url", "Dirección").sometimes().max(2048).placeholder("https://sistema.miempresa.co/traza"))
                }))
                (ui::submit("Crear el aviso"))
            }
        })))
}

pub(super) async fn create(caller: Caller, Form(key, form): Form<New>) -> Out<Response> {
    let courier = caller.get::<Courier>();
    let (id, title, secret) = caller.write(|tx| {
        let endpoint = if *form.address == *OTHER {
            let written = form.url.as_deref().unwrap_or_default();
            courier.add(tx, written).map_err(|error| error.on("url"))?
        } else {
            form.address.to_string()
        };
        match form.case {
            None => {
                let (rule, secret) =
                    rule::create(tx, courier, &endpoint, form.topic, &form.title, &key)?;
                Ok((rule.rule_id, rule.title, secret))
            }
            Some(case) => {
                let order = Create {
                    case_id: case,
                    endpoint_key: Str::clip(&endpoint),
                    title: form.title,
                    acknowledged: true,
                    event_type: form.topic,
                };
                let (made, secret) = subscription::create(tx, courier, &order, &key)?;
                Ok((made.subscription_id, made.title, secret))
            }
        }
    })?;
    Ok(made(&id, &title, &secret).into_response())
}

/// The only page that ever shows the secret of a notice.
fn made(id: &str, title: &str, secret: &str) -> Page {
    settings(format!("Aviso para {title}"))
        .crumb(HERE, "Avisos automáticos")
        .lead("Guarda el secreto ahora en el programa que recibe los avisos. No se vuelve a mostrar.")
        .body(html! {
            div.stack {
                (once("Secreto", secret, "Copiar el secreto"))
                section {
                    h2 { "Cómo lo usa el programa" }
                    p { "Cada mensaje llega como una solicitud POST con tres encabezados, " code { "webhook-id" } ", " code { "webhook-timestamp" } " y " code { "webhook-signature" } ". Con el secreto y cualquiera de las bibliotecas de " a href="https://www.standardwebhooks.com" target="_blank" rel="noreferrer" { "Standard Webhooks" } " el programa comprueba que lo mandó Traza." }
                    p { "Si responde con un código entre 200 y 299, el mensaje queda entregado. Si no, Traza lo intenta cinco veces en unas tres horas." }
                }
                div.row {
                    (button(&format!("{}/probar", place(id)), html! {}, "Enviar un mensaje de prueba", "main"))
                    (ui::btn(&place(id), "Ver el aviso"))
                }
            }
        })
}
