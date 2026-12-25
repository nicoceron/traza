//! Notices to other systems: which address hears about which cases, and every message sent.

mod create;
mod message;
mod one;

use serde::Deserialize;
use traza_access::ui::integration_tabs;
use traza_cases::{Cases, ui::href};
use traza_db::{Names, Tx};
use traza_kit::{At, Result, error, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Column, Mark, Section},
};

use super::words;
use crate::webhook::{
    MANAGE, Topic,
    address::{self, Added, Address, Courier, Kind},
    delivery::{self, Delivery, State},
    rule::{self, Rule},
    subscription::{self, Subscription},
};

const HERE: &str = "/integrations/avisos";
/// Notices and messages that one page shows.
const MOST: usize = 100;
const LAST: usize = 20;

pub fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .form(HERE, create::create)
        .page("/integrations/avisos/nuevo", create::new)
        .page("/integrations/avisos/{notice}", one::one)
        .form("/integrations/avisos/{notice}/probar", one::test)
        .form("/integrations/avisos/{notice}/retirar", one::retire)
        .form("/integrations/avisos/direcciones/{address}/quitar", remove)
        .page("/integrations/avisos/mensajes/{message}", message::message)
        .form("/integrations/avisos/mensajes/{message}/enviar", message::again)
}

fn place(id: &str) -> String {
    format!("{HERE}/{id}")
}

/// Where a notice about one case is made.
pub fn about(case: &str) -> String {
    format!("{HERE}/nuevo?caso={case}")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

/// A rule or a subscription, as whoever made it sees them.
struct Notice {
    id: String,
    title: String,
    topic: Topic,
    /// Its case with its title. A notice without one is about all of them.
    case: Option<(String, String)>,
    endpoint: String,
    created_by: String,
    created_at: At,
    ended: bool,
}

impl Notice {
    fn of_rule(rule: Rule) -> Self {
        Self {
            id: rule.rule_id,
            title: rule.title,
            topic: rule.topic,
            case: None,
            endpoint: rule.endpoint_key,
            created_by: rule.created_by,
            created_at: rule.created_at,
            ended: rule.revoked_at.is_some(),
        }
    }

    fn of_case(tx: &Tx, cases: &Cases, item: Subscription) -> Self {
        let title = cases.get(tx, &item.case_id, None).map(|work| work.title.to_string());
        Self {
            id: item.subscription_id,
            title: item.title,
            topic: item.event_type,
            case: Some((
                item.case_id,
                title.unwrap_or_else(|_| "Un caso que no puedes abrir".into()),
            )),
            endpoint: item.endpoint_key,
            created_by: item.created_by,
            created_at: item.created_at,
            ended: item.revoked_at.is_some(),
        }
    }

    /// The notice with this identifier. A message about one case of a rule belongs to the rule.
    fn open(tx: &Tx, cases: &Cases, id: &str) -> Result<Self> {
        match rule::get(tx, id) {
            Ok(rule) => Ok(Self::of_rule(rule)),
            Err(_) => Ok(Self::of_case(tx, cases, subscription::get(tx, id)?)),
        }
    }

    fn all(tx: &Tx, cases: &Cases) -> Result<Vec<Self>> {
        let mut all: Vec<Self> = rule::list(tx)?.into_iter().map(Self::of_rule).collect();
        let chosen = subscription::chosen(tx, MOST)?;
        all.extend(chosen.into_iter().map(|item| Self::of_case(tx, cases, item)));
        Ok(all)
    }

    fn about(&self) -> Html {
        html! {
            @match &self.case {
                Some((id, title)) => a href=(href(id, "")) { (title) },
                None => "Todos los casos",
            }
        }
    }
}

/// Where an address leads, in words.
fn target(key: &str, addresses: &[Address]) -> String {
    match addresses.iter().find(|address| address.key == key) {
        Some(address) if address.kind == Kind::Inbox => "Buzón de prueba de Traza".into(),
        Some(address) => address.host(),
        None => format!("{key}, que ya no está"),
    }
}

fn settings(title: impl Into<String>) -> Page {
    Page::new(title, Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/integrations", "Integraciones")
}

fn state(delivery: &Delivery) -> Html {
    let mark = match delivery.state {
        State::Pending => Mark::Open,
        State::Sending => Mark::Half,
        State::Delivered => Mark::Full,
        State::Dead => Mark::Due,
        State::Cancelled => Mark::Stop,
    };
    ui::mark(mark, delivery.state.label())
}

fn why(code: &str) -> &'static str {
    error::explain(code).unwrap_or("No se pudo enviar.")
}

async fn list(caller: Caller) -> Out<Page> {
    caller.require(MANAGE)?;
    let (cases, courier) = (caller.get::<Cases>(), caller.get::<Courier>());
    let (all, addresses, own, recent, names) = caller.read(|tx| {
        let addresses = courier.addresses(tx)?;
        let own = addresses.iter().filter(|address| address.kind == Kind::Own);
        let own = own
            .map(|address| Ok((address.clone(), address::added(tx, &address.key)?)))
            .collect::<Result<Vec<_>>>()?;
        let recent = delivery::recent(tx, None, LAST)?;
        Ok((Notice::all(tx, cases)?, addresses, own, recent, tx.names()?))
    })?;
    let (ended, active): (Vec<_>, Vec<_>) = all.into_iter().partition(|notice| notice.ended);
    let start = || ui::main_btn("/integrations/avisos/nuevo", "Crear un aviso");
    Ok(Page::new("Integraciones", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead("Traza le avisa a otro programa cuando cambia un caso o una empresa vigilada.")
        .actions(html! { @if !active.is_empty() { (start()) } })
        .body(html! {
            (integration_tabs())
            @if active.is_empty() {
                (ui::empty("Ningún programa recibe avisos",
                    "El aviso llega firmado a la dirección que elijas, con el código del caso y sin su contenido.",
                    start()))
            } @else {
                section { h2 { "Avisos activos" } (table(&active, &addresses, "Avisos activos")) }
            }
            @if !recent.is_empty() { (sent(&recent)) }
            @if !own.is_empty() { (owned(&own, &names)) }
            @if !ended.is_empty() {
                (ui::more("Avisos retirados", table(&ended, &addresses, "Avisos retirados")))
            }
        }))
}

/// Addresses that somebody of this workspace added.
fn owned(own: &[(Address, Option<Added>)], names: &Names) -> Html {
    let columns = [Column::new("Dirección"), Column::new("La agregó"), Column::fit("")];
    let rows = own.iter().map(|(address, added)| {
        let remove = format!("quitar-{}", address.key);
        vec![
            ui::cell(html! { (address.host()) small { (hidden_part(&address.url)) } }),
            ui::cell(html! { @if let Some(added) = added {
                (names.of(&added.by)) ", " (words::moment(added.at))
            } }),
            ui::cell(ui::button_dialog(&remove, "Quitar", "small danger")),
        ]
    });
    html! {
        section {
            h2 { "Direcciones de este espacio" }
            (ui::table(columns).label("Direcciones de este espacio").rows(rows))
            @for (address, _) in own { (removing(address)) }
        }
    }
}

/// An address without what comes after its host, which often carries a password.
fn hidden_part(url: &str) -> String {
    let secure = url.starts_with("https:");
    format!("{}://{}/…", if secure { "https" } else { "http" }, address::host(url))
}

fn removing(address: &Address) -> Html {
    let action = format!("{HERE}/direcciones/{}/quitar", address.key);
    let body = html! {
        p { "Los avisos que van a esta dirección se retiran y lo que estaba por enviarse no sale." }
        div.row { button.btn.danger type="submit" { "Quitar la dirección" } }
    };
    let title = format!("Quitar {}", address.host());
    ui::dialog(&format!("quitar-{}", address.key), &title, ui::form(&action, body))
}

fn table(notices: &[Notice], addresses: &[Address], label: &str) -> Html {
    let columns = [
        Column::new("Aviso"),
        Column::new("Cuándo"),
        Column::new("De qué casos"),
        Column::new("Va a"),
    ];
    let table = ui::table(columns).label(label).rows(notices.iter().map(|notice| {
        vec![
            ui::cell(html! { a href=(place(&notice.id)) { (notice.title) } }),
            ui::cell(notice.topic.label()),
            ui::cell(notice.about()),
            ui::cell(target(&notice.endpoint, addresses)),
        ]
    }));
    html! { (table) }
}

/// Messages that went out or are about to, each with its own page.
pub fn sent(all: &[Delivery]) -> Html {
    let columns = [Column::new("Mensaje"), Column::new("Estado"), Column::new("Cuándo")];
    let rows = all.iter().map(|delivery| {
        let link = format!("{HERE}/mensajes/{}", delivery.delivery_id);
        let next = matches!(delivery.state, State::Pending | State::Sending);
        vec![
            ui::cell(html! { a href=(link) { (delivery.event_type.label()) } }),
            ui::cell(html! {
                (state(delivery))
                @if let Some(code) = &delivery.last_error { small { (why(code)) } }
            }),
            ui::cell(html! {
                @match delivery.delivered_at {
                    Some(at) => (words::moment(at)),
                    None if next => { "Próximo intento " (words::moment(delivery.next_attempt_at)) },
                    None => span.muted { "No llegó" },
                }
            }),
        ]
    });
    html! {
        section {
            h2 { "Mensajes enviados" }
            (ui::table(columns).label("Mensajes enviados").rows(rows))
        }
    }
}

fn reason(label: &str) -> ui::Field {
    ui::textarea("reason", label)
        .min(10)
        .max(1000)
        .hint("Queda en el historial. Al menos 10 letras.")
}

async fn remove(
    caller: Caller,
    Path(key): Path<String>,
    Form(_, _): Form<Nothing>,
) -> Out<Response> {
    let courier = caller.get::<Courier>();
    caller.write(|tx| courier.remove(tx, &key))?;
    Ok(redirect_with(HERE, "Dirección quitada"))
}
