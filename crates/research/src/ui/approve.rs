//! A plan before somebody approves it: what will be asked, to whom, and what stays without an
//! answer. Nothing is asked until a person says so.

use serde::Deserialize;
use traza_access::plan::{Product, opens};
use traza_atlas::browse::{self, Filters};
use traza_db::{Key, Tx};
use traza_kit::{Digest, Error, Result, Str, fmt, text::excerpt, unchecked};
use traza_web::{
    App, Caller, Form, Html, Out, Page, Path, Query, Response, Routes,
    axum::response::IntoResponse as _,
    html, redirect,
    ui::{self, Tone},
};

use super::{
    HERE, NEW, address,
    fields::{Asked, FORM},
    page,
};
use crate::{
    capability::Context,
    plan::{self, Disposition, Input, Preview, Unsupported},
    run::{self, Run, Start, work},
    store::{self, Approve, Investigation, PlanVersion, READ, RUN, Revise},
    words,
};

const APPROVE: &str = "/investigations/aprobar";
/// Tables of the State named beside a plan.
const TABLES: usize = 5;

pub(super) fn routes() -> Routes {
    const CHANGE: &str = "/investigations/{id}/cambiar";
    Routes::new().page(NEW, new).form(APPROVE, approve).page(CHANGE, change).form(CHANGE, revise)
}

async fn new(caller: Caller, Query(asked): Query<Asked>) -> Out<Response> {
    caller.require(READ)?;
    if asked.is_empty() {
        return Ok(redirect(HERE));
    }
    let desk = Desk { asked: asked.read(), path: NEW.into(), prior: None };
    Ok(desk.page(&caller, "Nueva investigación").into_response())
}

async fn change(caller: Caller, Path(id): Path<String>, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require(RUN)?;
    let prior = caller.read(|tx| store::plan(tx, &id, None))?;
    let asked = if asked.is_empty() { Asked::of(&prior.plan.input) } else { asked.read() };
    let question = excerpt(&prior.plan.input.question, 60);
    let path = format!("{HERE}/{id}/cambiar");
    let page = Desk { asked, path, prior: Some(prior) }.page(&caller, "Cambiar el plan");
    Ok(page.crumb(format!("{HERE}/{id}"), question))
}

/// A plan that somebody is putting together.
struct Desk {
    asked: Asked,
    path: String,
    /// The approved plan that this one takes the place of.
    prior: Option<PlanVersion>,
}

/// The plan of some fields. A step taken out that another change already removed is forgotten.
fn compiled(app: &App, asked: &Asked) -> Result<Preview> {
    let context = Context::now(app);
    let mut input = asked.input()?;
    let taken = std::mem::take(&mut input.excluded_steps);
    for step in taken.into_vec() {
        let mut other = input.clone();
        if other.excluded_steps.try_push(step).is_ok() && plan::compile(&other, &context).is_ok() {
            input = other;
        }
    }
    plan::compile(&input, &context)
}

impl Desk {
    fn page(&self, caller: &Caller, title: &str) -> Page {
        page(title).crumb(HERE, "Investigaciones").body(html! {
            div.split {
                div.stack id="plan" {
                    @match compiled(caller, &self.asked) {
                        Ok(plan) => (self.plan(caller, &plan)),
                        Err(error) => {
                            p.sr data-say { (error.message()) }
                            (ui::notice(Tone::Warn, "Falta un dato para armar el plan", error.message()))
                        }
                    }
                }
                aside.stack {
                    h2 { "Lo que se busca" }
                    (self.asked.draw(&self.path))
                }
            }
        })
    }

    fn plan(&self, caller: &Caller, plan: &Preview) -> Html {
        let steps = &plan.steps;
        let count = fmt::count(steps.len() as i64, "consulta", "consultas");
        let taken = || plan.input.excluded_steps.iter().map(|step| step.as_str());
        let without = |step| self.asked.without(&self.path, taken().chain([step]));
        html! {
            p.sr data-say { "El plan tiene " (count) }
            // The steps taken out stay out when somebody changes a field.
            @for step in taken() { input type="hidden" name="quitar" value=(step) form=(FORM); }
            section {
                h2 { "Esto se va a consultar" }
                @if steps.is_empty() {
                    p { "Nada todavía. Mira abajo qué falta." }
                } @else {
                    ol.items {
                        @for step in steps {
                            li {
                                div {
                                    h3 { (step.subquestion) }
                                    p { (words::sources(step)) }
                                }
                                div.aside {
                                    a.btn.quiet.small href=(without(&step.step_id)) data-swap="#plan"
                                        aria-label={ "Quitar " (step.title) } { "Quitar" }
                                }
                            }
                        }
                    }
                }
            }
            @if !plan.unsupported.is_empty() { (self.left_out(plan)) }
            (self.button(caller, plan))
            (tables(caller, &plan.input))
        }
    }

    /// What nobody will ask, with the reason and a way to put back what somebody took out.
    fn left_out(&self, plan: &Preview) -> Html {
        let back = |item: &Unsupported| {
            let step = item.item_id.strip_prefix("excluded-")?.to_owned();
            let rest = plan.input.excluded_steps.iter().map(|other| other.as_str());
            Some(self.asked.without(&self.path, rest.filter(|other| *other != step)))
        };
        html! {
            section {
                h2 { "Esto queda sin responder" }
                ul.items {
                    @for item in &plan.unsupported {
                        li {
                            div {
                                h3 { (item.label) }
                                p {
                                    (item.reason)
                                    @if item.disposition == Disposition::Missing {
                                        " " a href={ "#" (FORM) } { "Completar" }
                                    }
                                }
                            }
                            @if let Some(back) = back(item) {
                                div.aside {
                                    a.btn.quiet.small href=(back) data-swap="#plan"
                                        aria-label={ "Volver a poner " (item.label) } { "Volver a poner" }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    fn button(&self, caller: &Caller, plan: &Preview) -> Html {
        if !plan.executable {
            return html! {};
        }
        if !caller.can(RUN) {
            return html! { p { "Tu acceso permite leer investigaciones, no empezarlas. Pídele a alguien de tu equipo que apruebe este plan." } };
        }
        let same = |prior: &PlanVersion| prior.plan.preview_sha256 == plan.preview_sha256;
        if self.prior.as_ref().is_some_and(same) {
            return html! { p { "Es el mismo plan que ya aprobaste. Cambia lo que se busca o quita una consulta." } };
        }
        let fields = html! {
            (ui::hidden("entrada", serde_json::json!(plan.input)))
            (ui::hidden("vista", &plan.preview_sha256))
            @if let Some(prior) = &self.prior { (ui::hidden("version", prior.version)) }
            p { "Traza consulta solo lo que está en esta lista. Puedes cerrar la página mientras trabaja." }
            (ui::submit("Aprobar y empezar"))
        };
        ui::form(self.prior.as_ref().map_or(APPROVE, |_| &self.path), fields)
    }
}

/// Tables that nobody reads for the plan and that may help whoever asks.
fn tables(caller: &Caller, input: &Input) -> Html {
    if input.subject().is_some() && input.procurement_term.is_none() {
        // The words of a question about one company do not find tables, and its number does.
        let nit = input.subject_nit.as_deref().unwrap_or_default();
        return html! {
            @if opens(caller, Product::Everything) {
                p { a href=(address("/sources/rastro", [("nit", nit)])) { "Ver qué tablas del Estado nombran una empresa" } }
            }
        };
    }
    let about = input.procurement_term.as_deref().unwrap_or(&input.question);
    let query = excerpt(about, 190);
    let filters = Filters { q: Str::new(&query).ok(), ..Filters::default() };
    let Ok(found) = browse::find(&filters) else { return html! {} };
    if found.entries.is_empty() {
        return html! {};
    }
    html! {
        section {
            h2 { "Otras tablas del Estado que podrían servir" }
            ul role="list" {
                @for entry in found.entries.iter().take(TABLES) {
                    li { a href=(entry.href()) { (entry.title) } ", " (entry.publisher) }
                }
            }
            p { a href=(address("/sources", [("q", &query)])) { "Buscar en el Atlas de fuentes" } }
        }
    }
}

/// The plan that somebody saw, as the page wrote it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Approval {
    entrada: Str<2, 20_000>,
    vista: Digest,
    version: Option<i64>,
}
unchecked!(Approval);

impl Approval {
    fn input(&self) -> Result<Input> {
        serde_json::from_str(&self.entrada).map_err(|_| {
            Error::invalid(
                "INVESTIGATION_PLAN_UNREADABLE",
                "La página ya no es válida. Ábrela de nuevo.",
            )
        })
    }
}

/// Starts the plan that was just approved, in the same change.
fn begin(tx: &Tx, key: &Key, saved: &Investigation) -> Result<Run> {
    let plan_sha256 = Digest::new(&saved.plan.sha256).map_err(Error::internal)?;
    let start = Start { plan_version: saved.plan.version, plan_sha256 };
    run::start(tx, &key.part("start"), &saved.investigation_id, &start)
}

async fn approve(caller: Caller, Form(key, form): Form<Approval>) -> Out<Response> {
    let body = Approve { input: form.input()?, preview_sha256: form.vista };
    let context = Context::now(&caller);
    let run = caller.write(|tx| begin(tx, &key, &store::create(tx, &key, &body, &context)?))?;
    work::soon(&caller, &run);
    Ok(redirect(format!("{HERE}/{}", run.investigation_id)))
}

async fn revise(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Approval>,
) -> Out<Response> {
    let body = Revise {
        input: form.input()?,
        preview_sha256: form.vista,
        expected_version: form.version.unwrap_or_default(),
    };
    let context = Context::now(&caller);
    let run =
        caller.write(|tx| begin(tx, &key, &store::revise(tx, &key, &id, &body, &context)?))?;
    work::soon(&caller, &run);
    Ok(redirect(format!("{HERE}/{id}")))
}
