//! Closing and opening a source. What will happen is on screen before anybody decides.

use serde::Deserialize;
use traza_kit::{Digest, Error, Result, Str, choice, fmt, text::together, unchecked};
use traza_net::{Access, Lake};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Section},
};

use super::{DATA, href, meaning_href, versions::LIST, work};
use crate::{
    adoption,
    capability::{DIRECTORY, State},
    catalog,
    decision::{Action, Decide},
    operations::{self, Detail},
    reader,
};

const PAGE: &str = "/source-operations/{id}/{paso}";

pub(super) fn routes() -> Routes {
    Routes::new().page(PAGE, page).form(PAGE, decide)
}

choice! {
    /// The addresses of the three decisions.
    enum Step {
        Pause = "pausar" => "Poner en pausa",
        Withdraw = "retirar" => "Retirar",
        Open = "abrir" => "Volver a abrir",
    }
}

impl Step {
    fn read(name: &str) -> Result<Self> {
        Self::parse(name).ok_or_else(|| {
            Error::missing("NOT_FOUND", "Esa página no existe o cambió de dirección.")
        })
    }

    const fn action(self) -> Action {
        match self {
            Self::Pause => Action::Quarantine,
            Self::Withdraw => Action::Withdraw,
            Self::Open => Action::Restore,
        }
    }

    /// What people read while it is closed, for whoever has nothing better to say.
    const fn message(self) -> &'static str {
        match self {
            Self::Pause => "Estamos revisando esta fuente. Vuelve a intentarlo más tarde.",
            Self::Withdraw => "Traza dejó de usar esta fuente.",
            Self::Open => "La fuente está en servicio de nuevo.",
        }
    }
}

async fn page(caller: Caller, Path((id, step)): Path<(String, String)>) -> Out<Page> {
    let step = Step::read(&step)?;
    let lake = caller.get::<Lake>();
    let (detail, stuck) = caller.read(|tx| {
        let detail = operations::detail(tx, lake, &id)?;
        Ok((detail, id == DIRECTORY && adoption::stuck(tx, lake)?))
    })?;
    let source = &detail.overview;
    let label = source.binding.label;
    let title = match step {
        Step::Pause => "Poner en pausa una fuente",
        Step::Withdraw => "Retirar una fuente",
        Step::Open => "Volver a abrir una fuente",
    };
    let page = Page::new(title, Section::Settings)
        .crumb("/source-operations", "Estado de las fuentes")
        .crumb(href(&id), label)
        .lead(label);
    if !step.action().allowed(source.serving.state) {
        let now = format!("Esta fuente está así ahora. {}.", source.serving.state.label());
        let back = ui::btn(&href(&id), "Volver a la fuente");
        return Ok(page.body(ui::empty("No hay nada que cambiar", now, back)));
    }
    if step == Step::Open && missing(&detail) {
        let why = if source.runtime.is_some() {
            "Esta instalación no guarda esta capa, así que no hay nada que comprobar. Cuando la \
             tenga, vuelve aquí para abrirla."
        } else {
            "El archivo de esta capa se dañó o ya no está, así que no hay nada que comprobar. \
             Cuando esta instalación la tenga de nuevo, vuelve aquí para abrirla."
        };
        let how = ui::btn(DATA, "Ver cómo se leen los datos");
        return Ok(page.body(ui::empty("Todavía no se puede abrir", why, how)));
    }
    if step == Step::Open && stuck {
        let why = "El archivo de la versión elegida se dañó. Cuando elijas otra, vuelve aquí para \
                   abrir el directorio.";
        let how = ui::btn(LIST, "Elegir otra versión");
        return Ok(page.body(ui::empty("Todavía no se puede abrir", why, how)));
    }
    let live = lake.net().access() != Access::Off;
    Ok(page.body(html! {
        div.split {
            div.stack {
                section { h2 { "Qué va a pasar" } (consequences(step, &detail, live)) }
                section { h2 { "Tu decisión" } (form(step, &detail)) }
            }
            aside.stack {
                section { h2 { "Qué depende de ella" } (work::list(&detail.impact)) }
            }
        }
    }))
}

/// A layer opens again only when its stored file proves to be complete, so it has to be here.
fn missing(detail: &Detail) -> bool {
    let source = &detail.overview;
    catalog::layer_of(&source.binding.capability_id).is_some()
        && source.runtime.as_ref().is_none_or(|now| !now.configured)
}

fn consequences(step: Step, detail: &Detail, live: bool) -> Html {
    let binding = detail.overview.binding;
    let surfaces = together(binding.surfaces, "y");
    let others = detail.impact.unaffected_capabilities.len() as i64;
    html! {
        ul {
            @match step {
                Step::Pause | Step::Withdraw => {
                    li { "Deja de responder para todos desde la próxima consulta en " (surfaces) "." }
                    li { "Lo que ya está guardado se conserva. Los casos avisan que la evidencia que salió de ella está en pausa. Mientras tanto nadie puede citarla, y las evaluaciones y relaciones que ya la citan no sirven para aprobar." }
                    @if binding.watches_depend { li { "Los lotes y seguimientos dejan de consultarla y lo dicen en su resultado." } }
                    li { "Las otras " (fmt::int(others)) " fuentes siguen igual." }
                    @if step == Step::Pause { li { "Sigue cerrada hasta que alguien la vuelva a abrir." } }
                    @else { li { "Queda como retirada. Se puede volver a abrir si hace falta." } }
                    @if missing(detail) { li { "Esta instalación no tiene ahora esta capa. Solo se podrá volver a abrir cuando la tenga." } }
                }
                Step::Open => {
                    li { "Vuelve a responder para todos desde la próxima consulta en " (surfaces) "." }
                    li { "La evidencia que salió de ella se puede volver a citar en los casos." }
                    (checks(detail, live))
                }
            }
            li { "La decisión queda en la historia de la fuente con tu nombre." }
        }
    }
}

/// What Traza looks at again before opening a source that it closed on its own.
fn checks(detail: &Detail, live: bool) -> Html {
    let (damaged, changed): (Vec<_>, Vec<_>) = detail
        .schema_incidents
        .iter()
        .partition(|item| item.incident.first_observation.is_damage());
    let asks = !reader::tables(&detail.impact.capability_id).is_empty();
    html! {
        @if !damaged.is_empty() { li { "Antes de abrirla, Traza lee el archivo guardado completo. Si sigue dañado, no la abre." } }
        @if !changed.is_empty() { li { "Antes de abrirla, Traza comprueba que estén todas las columnas que necesita. Si falta alguna, no la abre." } }
        @if !changed.is_empty() && asks && !live {
            li {
                "Las consultas en vivo están apagadas. Si esta instalación no guarda una copia de la tabla, no se podrá comprobar. "
                a href=(DATA) { "Ver cómo se leen los datos" }
            }
        }
        @for mapping in &detail.overview.serving.blocking_contracts {
            li { "Alguien rechazó lo que significan sus datos, así que primero hay que " a href=(meaning_href(mapping)) { "revisar ese significado" } "." }
        }
    }
}

fn form(step: Step, detail: &Detail) -> Html {
    let id = &detail.impact.capability_id;
    let source = &detail.overview;
    // Whoever retires a paused source usually means the message that is already there.
    let message = source.serving.customer_message.as_deref();
    let message = message.filter(|_| step == Step::Withdraw).unwrap_or(step.message());
    let button = match step {
        Step::Pause => "Poner en pausa para todos",
        Step::Withdraw => "Retirar para todos",
        Step::Open => "Volver a abrir para todos",
    };
    let (reason, hint) = match step {
        Step::Open => {
            ("Qué comprobaste", "Al menos diez caracteres. Queda en la historia de la fuente.")
        }
        _ => (
            "Por qué",
            "Al menos diez caracteres. Queda en la historia, que solo ve quien administra las fuentes.",
        ),
    };
    ui::form(
        &format!("{}/{step}", href(id)),
        html! {
            @if let Some(revision) = source.serving.decision_revision { (ui::hidden("revision", revision)) }
            @if !detail.schema_incidents.is_empty() { (ui::hidden("cambios", &detail.schema_incident_snapshot_sha256)) }
            (ui::textarea("motivo", reason).max(2000).hint(hint))
            @if step == Step::Open { (ui::hidden("mensaje", message)) }
            @else {
                (ui::textarea("mensaje", "Qué leerá quien la necesite").value(message).max(300)
                    .hint("Aparece en las páginas que usan esta fuente. Di qué pasa y cuándo volver."))
            }
            div.row {
                button class={ "btn " (if step == Step::Open { "main" } else { "danger" }) } type="submit" { (button) }
                (ui::link_btn(&href(id), "Volver sin cambiar nada"))
            }
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decided {
    revision: Option<i64>,
    /// The detected changes that were on screen.
    cambios: Option<Digest>,
    motivo: Str<10, 2000>,
    mensaje: Str<10, 300>,
}
unchecked!(Decided);

async fn decide(
    caller: Caller,
    Path((id, step)): Path<(String, String)>,
    Form(key, form): Form<Decided>,
) -> Out<Response> {
    let step = Step::read(&step)?;
    let body = Decide {
        incident_snapshot_sha256: form.cambios.filter(|_| step == Step::Open),
        expected_revision: form.revision,
        action: step.action(),
        reason: form.motivo,
        customer_message: form.mensaje,
    };
    let done = operations::decide(&caller, &id, &body, &key).await?;
    let message = match done.state {
        State::Active => "La fuente está en servicio de nuevo",
        State::Withdrawn => "La fuente quedó retirada",
        State::Quarantined | State::Blocked => "La fuente quedó en pausa",
    };
    Ok(redirect_with(href(&id), message))
}
