//! Keys for other systems, in words that whoever creates one can decide with.

use serde::Deserialize;
use traza_kit::{At, Check, Error, List, Rule, Str, fmt, rule, time};
use traza_net::Partner;
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes,
    axum::response::IntoResponse,
    html, redirect_with,
    ui::{self, Cell, Choice, Column, Mark, Tab, Tone},
};

use super::{once, settings};
use crate::{
    accounts::{self, Blocked, CreateAccount, RevokeAccount, Scope, ServiceAccount},
    plan::programs,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/integrations", list)
        .page("/integrations/nueva", new)
        .form("/integrations", create)
        .form("/integrations/{id}/revocar", revoke)
}

/// Parts of the page about other systems, for every slice that has one.
pub fn integration_tabs() -> Html {
    ui::tabs(
        "Integraciones",
        &[
            Tab::new("/integrations", "Claves de acceso"),
            Tab::new("/integrations/avisos", "Avisos automáticos"),
        ],
    )
}

async fn list(caller: Caller) -> Out<Page> {
    let (current, revoked, names) = caller
        .read(|tx| Ok((accounts::recent(tx, false)?, accounts::recent(tx, true)?, tx.names()?)))?;
    let (working, stopped): (Vec<_>, Vec<_>) =
        current.into_iter().partition(|account| account.usable);
    Ok(settings("Integraciones")
        .lead("Conecta otros programas con Traza sin prestarles la cuenta de nadie.")
        .actions(html! { @if !working.is_empty() { (ui::main_btn("/integrations/nueva", "Crear una clave")) } })
        .body(html! {
            (integration_tabs())
            @if working.is_empty() {
                (ui::empty("No hay claves funcionando",
                    "Cada programa recibe su propia clave. Eliges qué puede hacer y hasta cuándo.",
                    ui::main_btn("/integrations/nueva", "Crear una clave")))
            } @else {
                section {
                    h2 { "Claves que funcionan" }
                    (ui::table([Column::new("Clave"), Column::new("Puede"), Column::new("Vence"), Column::fit("")])
                        .label("Claves que funcionan")
                        .rows(working.iter().map(|account| row(account, names.of(&account.created_by)))))
                    @for account in &working { (revoking(account)) }
                }
            }
            @if !stopped.is_empty() {
                section {
                    h2 { "Claves que dejaron de funcionar" }
                    (ui::table([Column::new("Clave"), Column::new("Qué pasó"), Column::fit("")])
                        .label("Claves que dejaron de funcionar")
                        .rows(stopped.iter().map(stopped_row)))
                    @for account in &stopped { (revoking(account)) }
                }
            }
            @if !revoked.is_empty() {
                (ui::more(&format!("Claves revocadas ({})", fmt::int(revoked.len() as i64)), html! {
                    ul { @for account in &revoked { li { (account.display_name) @if let Some(at) = account.revoked_at { ", revocada el " (time::moment(at)) } } } }
                }))
            }
        }))
}

fn row(account: &ServiceAccount, author: &str) -> Vec<Cell> {
    vec![
        ui::cell(html! {
            strong { (account.display_name) }
            small { "La creó " (author) " el " (time::date(account.created_at.local_date())) }
        }),
        ui::cell(html! { (allowed(account)) }),
        ui::cell(html! {
            (time::date(account.expires_at.local_date()))
            small { (time::relative(account.expires_at, At::now())) }
        }),
        ui::cell(revoke_button(account)),
    ]
}

fn stopped_row(account: &ServiceAccount) -> Vec<Cell> {
    let reason = account.blocked_reason.unwrap_or(Blocked::Revoked);
    vec![
        ui::cell(html! { strong { (account.display_name) } }),
        ui::cell(html! { (ui::mark(Mark::Stop, reason.label())) }),
        ui::cell(revoke_button(account)),
    ]
}

/// Everything a key may do, as one sentence.
fn allowed(account: &ServiceAccount) -> String {
    let given = Scope::ALL.iter().filter(|scope| account.scopes.contains(scope));
    let mut labels: Vec<_> = given.map(|scope| scope.label().to_lowercase()).collect();
    if let Some(first) = labels.first_mut().and_then(|label| label.get_mut(..1)) {
        first.make_ascii_uppercase();
    }
    labels.join(", ")
}

fn revoke_button(account: &ServiceAccount) -> Html {
    ui::button_dialog(&format!("revocar-{}", account.api_client_id), "Revocar", "small danger")
}

fn revoking(account: &ServiceAccount) -> Html {
    let id = &account.api_client_id;
    let title = format!("Revocar {}", account.display_name);
    let action = format!("/integrations/{id}/revocar");
    let body = html! {
        p { "El programa que la usa deja de entrar desde ahora. No se puede deshacer. Para volver a conectarlo hay que crear otra clave." }
        (reason("Por qué la revocas"))
        div.row { button.btn.danger type="submit" { "Revocar la clave" } }
    };
    ui::dialog(&format!("revocar-{id}"), &title, ui::form(&action, body))
}

fn reason(label: &str) -> ui::Field {
    ui::textarea("reason", label).max(1000).hint("Queda en el historial. Al menos 10 letras.")
}

async fn new(caller: Caller) -> Out<Page> {
    caller.require("service_account:manage")?;
    caller.read(programs)?;
    let choices: Vec<_> = Scope::ALL
        .iter()
        .filter(|scope| caller.can(scope.as_str()))
        .map(|scope| Choice::new(scope.as_str(), scope.label()))
        .collect();
    Ok(settings("Crear una clave")
        .crumb("/integrations", "Integraciones")
        .lead("Dale solo lo que el programa necesita. Los permisos valen para todo el espacio.")
        .body(html! {
            @if exposed(&caller) { (open_network()) }
            (ui::form("/integrations", html! {
                (ui::text("display_name", "Para qué programa es").max(160).placeholder("Contabilidad"))
                (ui::multi("scopes", "Qué puede hacer", &choices, &[]))
                (ui::number("expires_in_days", "Días que funciona").value(30).between(Some(1), Some(90))
                    .hint("Entre 1 y 90. Después hay que crear otra."))
                (reason("Por qué la creas"))
                (ui::submit("Crear la clave"))
            }))
        }))
}

/// Whether keys would cross a network that anyone on it can read.
fn exposed(caller: &Caller) -> bool {
    let origin = &caller.cfg.origin;
    origin.scheme() != "https" && !Partner::is_loopback(origin)
}

fn open_network() -> Html {
    ui::note(
        Tone::Warn,
        "",
        "Esta dirección no cifra lo que viaja por la red. Quien esté en la misma red podría copiar la clave.",
    )
}

/// The fields of a new key. What a permission needs to be useful is added to it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewKey {
    display_name: Str<3, 160>,
    #[serde(default)]
    scopes: List<Scope, 9>,
    expires_in_days: u8,
    reason: Str<10, 1000>,
}

impl Check for NewKey {
    fn check(&self) -> Result<(), Rule> {
        rule!(!self.scopes.is_empty(), "SERVICE_SCOPE_REQUIRED", "scopes");
        rule!(
            (1..=90).contains(&self.expires_in_days),
            "SERVICE_EXPIRY_INVALID",
            "expires_in_days"
        );
        Ok(())
    }
}

impl NewKey {
    fn order(self) -> traza_kit::Result<CreateAccount> {
        let mut scopes = self.scopes.to_vec();
        for scope in self.scopes.iter() {
            scopes.extend(scope.needs());
        }
        scopes.sort();
        scopes.dedup();
        let scopes = List::new(scopes).map_err(Error::internal)?;
        Ok(CreateAccount {
            display_name: self.display_name,
            scopes,
            expires_in_days: self.expires_in_days,
            reason: self.reason,
        })
    }
}

async fn create(caller: Caller, Form(key, form): Form<NewKey>) -> Out<Response> {
    let order = form.order()?;
    order.check()?;
    let issued = accounts::create(&caller, &order, &key)?;
    let account = &issued.receipt.account;
    let Some(token) = &issued.bearer_token else {
        return Ok(redirect_with("/integrations", "Esa clave ya se había creado"));
    };
    let address = caller.cfg.link("/v1");
    Ok(settings(format!("Clave de {}", account.display_name))
        .crumb("/integrations", "Integraciones")
        .lead("Guárdala ahora en el programa que la va a usar. No se vuelve a mostrar.")
        .body(html! {
            div.stack {
                (once("Clave de acceso", token, "Copiar la clave"))
                @if exposed(&caller) { (open_network()) }
                (ui::facts([
                    ("Puede", html! { (allowed(account)) }),
                    ("Funciona hasta", html! { (time::moment(account.expires_at)) }),
                ]))
                section {
                    h2 { "Cómo la usa el programa" }
                    p { "Manda la clave en cada solicitud, en el encabezado Authorization, a direcciones que empiezan por " code { (address) } "." }
                    pre tabindex="0" { "curl -H \"Authorization: Bearer LA_CLAVE\" " (address) "/me" }
                    p.muted { "La clave deja de funcionar si quien la creó pierde el acceso. Si se filtra o se pierde, revócala y crea otra." }
                }
                div.row { (ui::btn("/integrations", "Volver a Integraciones")) }
            }
        })
        .into_response())
}

async fn revoke(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<RevokeAccount>,
) -> Out<Response> {
    let receipt = caller.write(|tx| accounts::revoke(tx, &id, &form, &key))?;
    let name = receipt.account.display_name;
    Ok(redirect_with("/integrations", format!("Revocaste la clave de {name}")))
}
