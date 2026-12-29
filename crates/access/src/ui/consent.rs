//! Where a person says yes or no to a program that wants to act for them.

use http::HeaderMap;
use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Result, choice, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes,
    axum::response::IntoResponse,
    forms_to, html, redirect,
    ui::{self, Choice, Section, Tone},
};
use url::Url;

use super::offer;
use crate::{
    connect::{self, Asked, CONSENT, Client, here},
    login,
    plan::meter,
    session::Jar,
};

const NO: &str = "/conectar/cancelar";

pub(super) fn routes() -> Routes {
    Routes::new().page(CONSENT, ask).form(CONSENT, allow).form(NO, refuse)
}

choice! {
    /// What a person lets a program do.
    enum Reach {
        Saves = "guardar" => "Leer y guardar",
        Reads = "leer" => "Solo leer",
    }
}

impl Reach {
    const fn explain(self) -> &'static str {
        match self {
            Self::Saves => {
                "Consulta los datos y lo que guardó tu equipo. También crea casos, notas e informes."
            }
            Self::Reads => "Consulta los datos y lo que guardó tu equipo, sin cambiar nada.",
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Looked {
    solicitud: String,
}
unchecked!(Looked);

/// A workspace where the program could enter.
struct Place {
    tenant: String,
    name: String,
    /// Whether its plan lets people connect an assistant.
    open: bool,
}

/// The workspaces of whoever is answering, with the current one first.
fn places(caller: &Caller, headers: &HeaderMap, tx: &Tx) -> Result<Vec<Place>> {
    let open = |tenant: &str| Ok::<_, traza_kit::Error>(meter::of(tx, tenant)?.assistant());
    let here = tx.tenant()?;
    let name = caller.viewer.workspace.clone();
    let mut places = vec![Place { tenant: here.into(), name, open: open(here)? }];
    let token = Jar::Session.read(&caller.cfg.origin, headers);
    if login::proven(tx, token.as_deref())?.is_some() {
        for (member, name) in login::other_places(tx)? {
            let open = open(&member.tenant_id)?;
            places.push(Place { tenant: member.tenant_id, name, open });
        }
    }
    Ok(places)
}

async fn ask(caller: Caller, headers: HeaderMap, Query(looked): Query<Looked>) -> Out<Response> {
    let token = &looked.solicitud;
    let ((client, asked), places) =
        caller.read(|tx| Ok((connect::pending(tx, token)?, places(&caller, &headers, tx)?)))?;
    let open: Vec<_> = places.iter().filter(|place| place.open).collect();
    let page = Page::new(format!("Conectar {}", client.name), Section::None)
        .plain()
        .lead(format!(
            "{} quiere usar Traza en tu nombre. Verá y hará lo mismo que tú hasta que lo desconectes.",
            client.name
        ))
        .body(html! {
            div.stack.narrow {
                (whose(&caller, &client, &asked.back, &places))
                @if open.is_empty() { (closed()) } @else { (form(token, &asked, &open)) }
                form id="no" method="post" action=(NO) { (ui::hidden("solicitud", token)) }
                @if open.is_empty() {
                    div.row { button.btn type="submit" form="no" { "Volver sin conectar" } }
                }
            }
        });
    Ok(forms_to(page.into_response(), &asked.back))
}

/// Who asks, where the answer goes and as whom it enters.
fn whose(caller: &Caller, client: &Client, back: &Url, places: &[Place]) -> Html {
    let host = back.host_str().unwrap_or_default();
    let site = client.site.as_deref().and_then(|site| Url::parse(site).ok());
    let site = site.as_ref().and_then(Url::host_str);
    let same = |site: &str| {
        let bare = |name: &str| name.trim_start_matches("www.").to_owned();
        bare(site) == bare(host)
    };
    let (goes, doubt) = if here(back) {
        let doubt = "Conéctalo solo si acabas de pedirlo desde un programa de este computador.";
        ("Un programa de este computador".to_owned(), Some(doubt.to_owned()))
    } else if back.scheme() == "https" {
        let doubt = match site {
            Some(site) if same(site) => None,
            Some(site) => Some(format!(
                "Dice que su sitio es {site}, pero la respuesta va a {host}. Traza no comprobó quién lo hizo. Conéctalo solo si acabas de pedirlo."
            )),
            None => Some(
                "Traza no comprobó quién lo hizo. Conéctalo solo si acabas de pedirlo.".to_owned(),
            ),
        };
        (host.to_owned(), doubt)
    } else {
        let doubt = "Conéctalo solo si acabas de pedirlo desde esa aplicación.";
        (format!("La aplicación que abre {}:", back.scheme()), Some(doubt.to_owned()))
    };
    html! {
        (ui::facts_lines([
            ("La respuesta va a", html! { (goes) }),
            ("Entra como", html! {
                (caller.viewer.name)
                @if let [only] = places { small { (only.name) } }
            }),
        ]))
        @if let Some(doubt) = doubt { (ui::note(Tone::Warn, "", doubt)) }
    }
}

fn closed() -> Html {
    ui::notice(
        Tone::Info,
        "Tu plan no incluye esta conexión",
        html! {
            p { "Con ella le preguntas a tu asistente de IA por entidades, contratos y empresas, y guarda lo que encuentre en tus casos." }
            (offer())
        },
    )
}

fn form(token: &str, asked: &Asked, places: &[&Place]) -> Html {
    let reaches = Reach::ALL.iter().filter(|reach| asked.writes || **reach == Reach::Reads);
    let reaches: Vec<_> = reaches
        .map(|reach| Choice::new(reach.as_str(), reach.label()).hint(reach.explain()))
        .collect();
    let first = if asked.writes { Reach::Saves } else { Reach::Reads };
    let names = places.iter().map(|place| Choice::new(&place.tenant, &place.name)).collect();
    ui::form(
        CONSENT,
        html! {
            (ui::hidden("solicitud", token))
            @if places.len() > 1 {
                (ui::select("espacio", "Espacio", names).value(&places[0].tenant))
            } @else { (ui::hidden("espacio", &places[0].tenant)) }
            (ui::radios("permiso", "Qué puede hacer", &reaches, first.as_str()))
            p { "Nunca podrá crear claves, borrar el espacio ni cambiar el pago. Lo que haga queda en el historial con tu nombre y el suyo." }
            div.row {
                button.btn.main type="submit" { "Conectar" }
                button.btn type="submit" form="no" { "Cancelar" }
            }
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Yes {
    solicitud: String,
    espacio: String,
    permiso: Reach,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct No {
    solicitud: String,
}
unchecked!(Yes, No);

async fn allow(caller: Caller, headers: HeaderMap, Form(_, form): Form<Yes>) -> Out<Response> {
    let session = Jar::Session.read(&caller.cfg.origin, &headers);
    let writes = form.permiso == Reach::Saves;
    let (client, address) = caller.write(|tx| {
        let (app, token) = (&caller.app, &form.solicitud);
        if form.espacio == tx.tenant()? {
            return connect::allow(app, tx, token, writes);
        }
        let identity = login::proven(tx, session.as_deref())?.ok_or_else(login::elsewhere)?;
        let place = login::place_in(tx, &identity, &form.espacio)?;
        let own = tx.as_person(&place.principal_id, &place.tenant_id)?;
        connect::allow(app, &own, token, writes)
    })?;
    Ok(answered(&client, address, true))
}

async fn refuse(caller: Caller, Form(_, form): Form<No>) -> Out<Response> {
    let (client, address) = caller.write(|tx| connect::refuse(&caller.app, tx, &form.solicitud))?;
    Ok(answered(&client, address, false))
}

/// Sends the person back to the program with the answer. An application of the computer opens
/// over this page, so the page says what happened.
fn answered(client: &Client, address: Url, yes: bool) -> Response {
    if matches!(address.scheme(), "https" | "http") {
        return redirect(address);
    }
    let name = &client.name;
    let (title, lead) = if yes {
        (format!("{name} quedó conectado"), "Sigue en la aplicación. Ya puedes cerrar esta página.")
    } else {
        (format!("{name} no se conectó"), "No le diste acceso a nada.")
    };
    let page = Page::new(title, Section::None).plain().lead(lead).body(html! {
        div.stack.narrow {
            div.row {
                a.btn.main href=(address) data-go { "Volver a " (name) }
                (ui::btn("/", "Ir a Traza"))
            }
        }
    });
    page.into_response()
}
