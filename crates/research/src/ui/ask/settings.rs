//! Turns the assistant on and off, and says how much it may spend.

use serde::Deserialize;
use traza_kit::{Check, Error, Result, Rule, Str, fmt, unchecked};
use traza_net::Lake;
use traza_source::month::Month;
use traza_web::{
    Caller, Form, Html, Out, Page, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section},
};

use super::answer::cost;
use crate::agent::{
    claude::Claude,
    key::{self, Assistant, Change, Giver, Model, OPERATE, Setup, Spent},
};

pub const PATH: &str = "/ajustes/asistente";
const KEYS: &str = "https://platform.claude.com/settings/keys";

pub(super) fn routes() -> Routes {
    Routes::new().page(PATH, show).form(PATH, change).form("/ajustes/asistente/quitar", forget)
}

async fn show(caller: Caller) -> Out<Page> {
    caller.require(OPERATE)?;
    let assistant = caller.get::<Assistant>();
    let (setup, spent) =
        caller.read(|tx| Ok((assistant.setup(tx)?, key::spent(tx, Month::of(tx.now()))?)))?;
    Ok(Page::new("Asistente", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(
            "Responde preguntas escritas con tus palabras. Usa Claude, el modelo de Anthropic, y \
             cada frase lleva los registros que la prueban.",
        )
        .body(html! {
            (standing(&setup, spent))
            (form(&setup))
            section {
                h2 { "Qué sale de aquí" }
                p { "Cada pregunta y lo que Claude lee para responderla se envían a Anthropic, que puede guardarlo hasta 30 días. Si la pregunta es sobre un caso, también viajan ese caso y sus documentos." }
                p { "El asistente solo lee. No cambia casos, no decide y no busca personas." }
            }
            @if setup.key == Some(Giver::Page) {
                (ui::button_dialog("quitar", "Quitar la clave", "quiet"))
                (ui::dialog("quitar", "Quitar la clave", ui::form(&format!("{PATH}/quitar"), html! {
                    p { "El asistente se apaga para todas las personas. Las respuestas que ya tienes se quedan." }
                    div.row { button.btn.danger type="submit" { "Quitar la clave" } }
                })))
            }
        }))
}

fn standing(setup: &Setup, spent: Spent) -> Html {
    let on = setup.key.is_some();
    let used = spent.questions > 0;
    html! {
        @if on || used {
            section {
                h2 { "Este mes" }
                p {
                    @if !used { "Todavía no hay preguntas. Puede gastar hasta US$ " (setup.month_usd) "." }
                    @else {
                        (fmt::count(spent.questions, "pregunta", "preguntas")) " por US$ " (cost(spent.cost_usd))
                        @if on { ", de US$ " (setup.month_usd) " que puede gastar" }
                        "."
                    }
                }
            }
        }
    }
}

fn form(setup: &Setup) -> Html {
    let models: Vec<Choice> = Model::ALL
        .iter()
        .map(|model| Choice::new(model.as_str(), model.label()).hint(model.about()))
        .collect();
    let field = ui::password("clave", "Clave de Anthropic").autocomplete("off").max(400);
    let field = if setup.key.is_some() {
        field.optional().hint("Ya hay una guardada. Escribe otra solo para cambiarla.")
    } else {
        field.hint("Empieza por sk-ant. Se guarda cifrada y nadie puede volver a verla.")
    };
    html! {
        section {
            (ui::form(PATH, html! {
                @if setup.key == Some(Giver::Installation) {
                    p { "La clave viene de la configuración de la instalación, así que se cambia allí." }
                } @else {
                    (field)
                    p { a href=(KEYS) target="_blank" rel="noopener noreferrer" { "Crear una clave en la consola de Anthropic" } }
                }
                (ui::radios("modelo", "Quién responde", &models, setup.model.as_str()))
                (ui::number("mes", "Dólares que puede gastar al mes").value(setup.month_usd)
                    .between(Some(1), Some(1_000))
                    .hint("Entre todos los espacios. Cuando se acaban, espera hasta el mes siguiente. Una pregunta nunca pasa de un dólar."))
                (ui::submit(if setup.key.is_some() { "Guardar" } else { "Encender" }))
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Changed {
    clave: Option<Str<1, 400>>,
    modelo: Model,
    mes: u32,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Gone {}
unchecked!(Gone);

impl Changed {
    fn change(&self) -> Change {
        Change { key: self.clave.clone(), model: self.modelo, month_usd: self.mes }
    }
}

impl Check for Changed {
    fn check(&self) -> Result<(), Rule> {
        self.change().check().map_err(|rule| {
            let field = if rule.field.as_deref() == Some("key") { "clave" } else { "mes" };
            Rule::on(rule.code, field)
        })
    }
}

/// Keeps a key only after Anthropic says that it works.
async fn change(caller: Caller, Form(_, form): Form<Changed>) -> Out<Response> {
    let assistant = caller.get::<Assistant>();
    let (setup, current) = caller.read(|tx| Ok((assistant.setup(tx)?, assistant.current(tx)?)))?;
    let key = match &form.clave {
        Some(key) if setup.key != Some(Giver::Installation) => {
            Some(traza_kit::env::Secret::new(key.to_string()))
        }
        _ => current,
    };
    let Some(key) = key else {
        return Err(Error::validation(Some("clave".into()), "FIELD_REQUIRED").into());
    };
    if form.clave.is_some() || form.modelo != setup.model {
        let claude = Claude::new(caller.get::<Lake>().net(), &key, form.modelo)?;
        claude.check().await.map_err(beside)?;
    }
    caller.write(|tx| assistant.change(tx, &form.change()))?;
    Ok(redirect_with(
        PATH,
        if setup.key.is_some() { "Quedó guardado" } else { "El asistente está encendido" },
    ))
}

/// What is wrong appears beside what the person has to change.
fn beside(error: Error) -> Error {
    match error.code() {
        "AGENT_KEY_REJECTED" => error.on("clave"),
        "AGENT_MODEL_UNAVAILABLE" => error.on("modelo"),
        _ => error,
    }
}

async fn forget(caller: Caller, Form(_, _): Form<Gone>) -> Out<Response> {
    caller.write(|tx| caller.get::<Assistant>().forget(tx))?;
    Ok(redirect_with(PATH, "El asistente quedó apagado"))
}
