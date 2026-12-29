//! The programs that act for each person: how to connect one, the ones that are, and the keys for
//! those that know nothing about asking.

use serde::Deserialize;
use traza_kit::{At, Check, Rule, Str, fmt, rule, time};
use traza_web::{
    App, Caller, Form, Html, MCP, Out, Page, Path, Response, Routes, Via,
    axum::response::IntoResponse,
    html, redirect_with,
    ui::{self, Cell, Choice, Column, Tone, cell},
};

use super::{integration_tabs, offer, once, settings};
use crate::{
    connect::{self, Connection},
    plan::allowance,
};

pub(super) const HERE: &str = "/integrations/agentes";
const KEY: &str = "/integrations/agentes/clave";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .page(KEY, new)
        .form(KEY, create)
        .form("/integrations/agentes/{id}/desconectar", disconnect)
}

async fn list(caller: Caller) -> Out<Page> {
    let page = settings("Integraciones")
        .lead("Pregúntale a tu asistente de IA por entidades, contratos y empresas, y deja que guarde el trabajo en Traza.");
    if caller.viewer.via == Via::Local {
        return Ok(page.body(html! {
            (integration_tabs())
            (how(&caller))
        }));
    }
    let (all, names, open) =
        caller.read(|tx| Ok((connect::list(tx)?, tx.names()?, allowance(tx)?.assistant())))?;
    let others = all.iter().any(|one| one.person != caller.viewer.principal);
    let who = |one: &Connection| others.then(|| names.of(&one.person).to_owned());
    let (keys, programs): (Vec<_>, Vec<_>) = all.iter().partition(|one| one.key);
    Ok(page.body(html! {
        (integration_tabs())
        @if !open { (closed()) }
        @if !programs.is_empty() {
            section {
                h2 { "Programas conectados" }
                (ui::table([Column::new("Programa"), Column::new("Puede"), Column::new("Último uso"), Column::fit("")])
                    .label("Programas conectados")
                    .rows(programs.iter().map(|one| row(one, who(one)))))
                @for one in &programs { (ending(one)) }
            }
        }
        @if open { (how(&caller)) }
        @if open || !keys.is_empty() {
            section {
                h2 { "Claves personales" }
                p { "Para un programa que no pide permiso por sí mismo, como un script, Zapier o n8n. La clave hace lo mismo que tú." }
                @if !keys.is_empty() {
                    (ui::table([Column::new("Clave"), Column::new("Puede"), Column::new("Último uso"), Column::new("Vence"), Column::fit("")])
                        .label("Claves personales")
                        .rows(keys.iter().map(|one| key_row(one, who(one)))))
                    @for one in &keys { (ending(one)) }
                }
                @if open { div.row { (ui::btn(KEY, "Crear una clave personal")) } }
            }
        }
    }))
}

fn closed() -> Html {
    ui::notice(
        Tone::Info,
        "Tu plan no incluye la conexión con asistentes de IA",
        html! {
            p { "Con ella le preguntas a Claude, ChatGPT o a tu propio programa, y responden con los datos y los casos de Traza." }
            (offer())
        },
    )
}

const fn reach(one: &Connection) -> &'static str {
    if one.writes { "Leer y guardar" } else { "Solo leer" }
}

fn title(one: &Connection, who: Option<String>) -> Cell {
    cell(html! {
        strong { (one.name) }
        small {
            @if let Some(who) = who { "De " (who) ", desde el " } @else { "Desde el " }
            (time::date(one.created_at.local_date()))
        }
    })
}

fn last(one: &Connection) -> Cell {
    cell(html! {
        @match one.used_at {
            Some(at) => a href=(format!("/integrations/actividad?conexion={}", one.id)) { (time::relative(at, At::now())) },
            None => "Todavía no",
        }
    })
}

fn row(one: &Connection, who: Option<String>) -> Vec<Cell> {
    vec![title(one, who), cell(html! { (reach(one)) }), last(one), cell(end_button(one))]
}

fn key_row(one: &Connection, who: Option<String>) -> Vec<Cell> {
    let mut row = row(one, who);
    let ends = one.expires_at.map(|at| time::date(at.local_date()));
    row.insert(3, cell(html! { (ends.unwrap_or_default()) }));
    row
}

const fn verb(one: &Connection) -> &'static str {
    if one.key { "Revocar" } else { "Desconectar" }
}

fn end_button(one: &Connection) -> Html {
    ui::button_dialog(&format!("quitar-{}", one.id), verb(one), "small danger")
}

fn ending(one: &Connection) -> Html {
    let action = format!("{HERE}/{}/desconectar", one.id);
    let title = format!("{} {}", verb(one), one.name);
    let body = html! {
        p {
            @if one.key { "El programa que la usa deja de entrar desde ahora. No se puede deshacer." }
            @else { "Deja de entrar desde ahora. Lo que ya guardó se queda en Traza. Puedes volver a conectarlo cuando quieras." }
        }
        div.row { button.btn.danger type="submit" { (verb(one)) } }
    };
    ui::dialog(&format!("quitar-{}", one.id), &title, ui::form(&action, body))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
traza_kit::unchecked!(Nothing);

async fn disconnect(caller: Caller, Path(id): Path<String>, _: Form<Nothing>) -> Out<Response> {
    let one = caller.write(|tx| connect::end(tx, &id))?;
    let said = if one.key { "Revocaste la clave" } else { "Desconectaste" };
    Ok(redirect_with(HERE, format!("{said} {}", one.name)))
}

async fn new(caller: Caller) -> Out<Page> {
    super::by_account(&caller)?;
    let reaches = [
        Choice::new("true", "Leer y guardar")
            .hint("Consulta y además crea casos, notas e informes."),
        Choice::new("false", "Solo leer").hint("Consulta sin cambiar nada."),
    ];
    let days = [("30", "Un mes"), ("90", "Tres meses"), ("365", "Un año")];
    let days = days.map(|(value, label)| Choice::new(value, label)).into();
    Ok(settings("Crear una clave personal")
        .crumb(HERE, "Integraciones")
        .lead("El programa que la use hará lo mismo que tú, con tu nombre.")
        .body(html! {
            @if super::keys::exposed(&caller) { (super::keys::open_network()) }
            (ui::form(KEY, html! {
                (ui::text("name", "Para qué programa es").max(60).placeholder("n8n"))
                (ui::radios("writes", "Qué puede hacer", &reaches, "false"))
                (ui::select("days", "Cuánto dura", days).value("90"))
                (ui::submit("Crear la clave"))
            }))
        }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewKey {
    name: Str<2, 60>,
    writes: bool,
    days: i64,
}

impl Check for NewKey {
    fn check(&self) -> Result<(), Rule> {
        rule!((1..=365).contains(&self.days), "SERVICE_EXPIRY_INVALID", "days");
        Ok(())
    }
}

async fn create(caller: Caller, Form(_, form): Form<NewKey>) -> Out<Response> {
    super::by_account(&caller)?;
    let (one, token) =
        caller.write(|tx| connect::key(tx, form.name.as_str(), form.writes, form.days))?;
    let address = caller.cfg.link("/v1");
    let page = settings(format!("Clave para {}", one.name))
        .crumb(HERE, "Integraciones")
        .lead("Guárdala ahora en el programa que la va a usar. No se vuelve a mostrar.")
        .body(html! {
            div.stack {
                (once("Clave personal", &token, "Copiar la clave"))
                @if super::keys::exposed(&caller) { (super::keys::open_network()) }
                (ui::facts([
                    ("Puede", html! { (reach(&one)) }),
                    ("Funciona hasta", html! { @if let Some(at) = one.expires_at { (time::moment(at)) } }),
                ]))
                section {
                    h2 { "Cómo la usa el programa" }
                    p { "Manda la clave en el encabezado Authorization de cada solicitud." }
                    pre tabindex="0" { "curl -H \"Authorization: Bearer LA_CLAVE\" " (address) "/me" }
                    p { a href="/desarrolladores" { "Todo lo que puede pedir" } }
                }
                div.row { (ui::btn(HERE, "Volver a Integraciones")) }
            }
        });
    Ok(page.into_response())
}

/// How to connect each program with this installation.
pub fn how(app: &App) -> Html {
    let address = app.cfg.link(MCP);
    html! {
        section {
            h2 { "Conectar un asistente" }
            @if app.cfg.local() {
                p { "Traza responde a los programas de este computador sin claves ni permisos. Los que solo funcionan en la web no llegan hasta aquí." }
            } @else {
                p { "Casi todos piden una sola cosa, que es esta dirección. Al conectarse abren Traza para que des el permiso." }
            }
            (once("Dirección de Traza", &address, "Copiar la dirección"))
            div {
                @for (name, steps) in ways(app, &address) { (ui::more(name, steps)) }
            }
        }
    }
}

fn command(text: &str) -> Html {
    html! { pre tabindex="0" { (text) } div.row { (ui::copy(text, "Copiar")) } }
}

/// What to do in each program, starting with the ones that most people use.
fn ways(app: &App, address: &str) -> Vec<(&'static str, Html)> {
    let local = app.cfg.local();
    let mut ways = Vec::new();
    if local {
        let config = "{\n  \"mcpServers\": {\n    \"traza\": { \"command\": \"traza\", \"args\": [\"mcp\"] }\n  }\n}";
        ways.push((
            "Claude para escritorio",
            html! {
                ol {
                    li { "Abre los ajustes de Claude, entra a Developer y pulsa Edit Config." }
                    li { "Agrega Traza al archivo que se abre y guárdalo." (command(config)) }
                    li { "Cierra Claude y vuelve a abrirlo." }
                }
            },
        ));
    } else {
        ways.push(("Claude", html! {
            ol {
                li { "Abre los " a href="https://claude.ai/customize/connectors" target="_blank" rel="noreferrer" { "conectores de Claude" } ", pulsa Add y luego Add custom connector." }
                li { "Pega la dirección de Traza y pulsa Continue y después Add." }
                li { "Pulsa Connect. Se abre Traza para que des el permiso." }
            }
            p { "En una cuenta de equipo lo agrega primero quien administra la organización." }
        }));
        ways.push(("ChatGPT", html! {
            ol {
                li { "Entra a ChatGPT en la web y enciende el " a href="https://developers.openai.com/api/docs/guides/developer-mode" target="_blank" rel="noreferrer" { "modo para desarrolladores" } "." }
                li { "En Plugins pulsa el signo más y elige Add custom MCP server." }
                li { "Pega la dirección de Traza, elige OAuth y termina. Se abre Traza para que des el permiso." }
            }
        }));
    }
    ways.push(("Claude Code", html! {
        (command(&format!("claude mcp add --transport http traza {address}")))
        @if !local { p { "Después escribe " code { "/mcp" } " dentro de Claude Code y elige traza para dar el permiso." } }
    }));
    ways.push(("Codex", command(&format!("codex mcp add traza --url {address}"))));
    ways.push(("Gemini", command(&format!("gemini mcp add --transport http traza {address}"))));
    ways.push((
        "Cursor",
        html! {
            div.row { a.btn href=(cursor(address)) { "Agregar Traza a Cursor" } }
        },
    ));
    ways.push((
        "Visual Studio Code",
        html! {
            div.row { a.btn href=(code(address)) { "Agregar Traza a Visual Studio Code" } }
        },
    ));
    ways.push(("Otro programa", html! {
        p { "Sirve cualquiera que entienda MCP. Este comando lo agrega a los que encuentre en tu computador." }
        (command(&format!("npx add-mcp {address}")))
        p { "Si lo programas tú, " a href="/desarrolladores" { "aquí está todo lo que puede pedir" } "." }
    }));
    ways
}

fn cursor(address: &str) -> String {
    use base64::{Engine, engine::general_purpose::STANDARD};
    let config = STANDARD.encode(serde_json::json!({"url": address}).to_string());
    let config: String = url::form_urlencoded::byte_serialize(config.as_bytes()).collect();
    format!("cursor://anysphere.cursor-deeplink/mcp/install?name=traza&config={config}")
}

fn code(address: &str) -> String {
    let config = serde_json::json!({"name": "traza", "type": "http", "url": address}).to_string();
    let config: String = url::form_urlencoded::byte_serialize(config.as_bytes()).collect();
    format!("vscode:mcp/install?{}", config.replace('+', "%20"))
}

/// How much something was used in a month, in words.
pub(super) fn answers(count: i64) -> String {
    fmt::count(count, "respuesta", "respuestas")
}
