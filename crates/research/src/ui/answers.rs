//! What an investigation answered, part by part. Every sentence leads to the records that say it,
//! and every part without an answer says why.

use std::collections::BTreeSet;

use traza_kit::{Result, nit};
use traza_market::names;
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Line, Tone},
};

use super::{
    HERE, ago,
    fields::Asked,
    record_href, said,
    sheet::{Sheet, Which},
    state, step_state,
};
use crate::{
    capability::Capability,
    observe::{Kind, Observation},
    plan::{Disposition, Step},
    run::{StepState, work},
    store::RUN,
    summary::{Claim, Lack, Part, Told, Unanswered},
};

/// Companies offered to go on with one of them.
const OFFERED: usize = 6;

pub(super) fn routes() -> Routes {
    Routes::new().page("/investigations/{id}", answers)
}

async fn answers(caller: Caller, Path(id): Path<String>, Query(which): Query<Which>) -> Out<Page> {
    let sheet = caller.read(|tx| Sheet::open(tx, &id, which.run.as_deref()))?;
    let Some(told) = &sheet.told else { return Ok(sheet.page(unstarted(&caller, &sheet))) };
    let busy = told.run.state.active();
    Ok(sheet.page(html! {
        div.stack id="investigacion" data-poll=[busy.then_some("2000")] {
            (sheet.tabs())
            (sheet.warnings())
            (standing(&caller, &sheet, told))
            @for part in &told.parts {
                @if let Some(step) = told.plan.plan.step(&part.step_id) {
                    (Answer { caller: &caller, sheet: &sheet, told, step, part }.draw()?)
                }
            }
            @if !told.plan.plan.unsupported.is_empty() {
                section {
                    h2 { "Lo que no se consultó" }
                    ul.items {
                        @for item in &told.plan.plan.unsupported {
                            li {
                                div {
                                    h3 { (item.label) }
                                    p {
                                        (item.reason)
                                        @if item.disposition == Disposition::Missing && sheet.changes(&caller) {
                                            " " a href={ (HERE) "/" (id) "/cambiar" } { "Completar" }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }))
}

/// A plan that was approved from another program and that nobody has started.
fn unstarted(caller: &Caller, sheet: &Sheet) -> Html {
    html! {
        (sheet.tabs())
        (ui::empty("Todavía no se ha consultado nada", "El plan está aprobado y nadie lo ha empezado.", html! {
            @if caller.can(RUN) { (again(sheet, "Empezar", "btn main")) }
        }))
    }
}

/// Runs the last approved plan.
fn again(sheet: &Sheet, text: &str, class: &str) -> Html {
    let plan = &sheet.saved.plan;
    ui::form(
        &format!("{HERE}/{}/empezar", sheet.saved.investigation_id),
        html! {
            (ui::hidden("version", plan.version))
            (ui::hidden("plan", &plan.sha256))
            button class=(class) type="submit" { (text) }
        },
    )
}

/// How the run goes, and what a person can order about it.
fn standing(caller: &Caller, sheet: &Sheet, told: &Told) -> Html {
    let run = &told.run;
    let id = &sheet.saved.investigation_id;
    let order = |what: &str, text: &str| {
        ui::form(
            &format!("{HERE}/{id}/{what}"),
            html! {
                (ui::hidden("run", &run.run_id))
                (ui::hidden("control", run.control_version))
                button.btn type="submit" { (text) }
            },
        )
    };
    let undone = run.steps.iter().any(|step| {
        matches!(step.state, StepState::Failed | StepState::Cancelled | StepState::Skipped)
    });
    let newer = run.plan_version != sheet.saved.latest_plan_version;
    html! {
        div.row.between {
            p.row {
                (state(run.state))
                span { "La empezó " (sheet.names.of(&run.created_by)) " " (ago(run.created_at)) "." }
            }
            @if sheet.changes(caller) {
                div.row {
                    @if run.state.active() {
                        (order("cancelar", "Cancelar"))
                    } @else {
                        @if undone && !newer { (order("retomar", "Repetir lo que faltó")) }
                        (again(sheet, "Consultar de nuevo", "btn"))
                        (ui::btn(&format!("{HERE}/{id}/cambiar"), "Cambiar el plan"))
                    }
                }
            }
        }
        @if newer && sheet.earlier().is_none() {
            (ui::note(Tone::Info, "", "El plan cambió después de esta consulta. Consulta de nuevo para usar el plan nuevo."))
        }
        @if work::stopped(caller, run) {
            (ui::note(Tone::Warn, "", "Esta copia de Traza tiene apagado el trabajo en segundo plano, así que la consulta no avanza."))
        }
    }
}

/// One part of the question with what was found for it.
struct Answer<'a> {
    caller: &'a Caller,
    sheet: &'a Sheet,
    told: &'a Told,
    step: &'a Step,
    part: &'a Part,
}

impl Answer<'_> {
    fn draw(&self) -> Result<Html> {
        let progress = self.told.run.step(&self.step.step_id);
        let pending = progress.filter(|step| step.state.pending());
        let lacks = self.part.lacks.iter().filter(|lack| lack.status != Lack::Pending);
        // Part of the step, such as one of the lists, says first which one it is.
        let reason = |lack: &Unanswered| {
            let whole = lack.subquestion == self.step.subquestion;
            if whole {
                lack.reason.clone()
            } else {
                format!("{} {}", lack.subquestion, lack.reason)
            }
        };
        Ok(html! {
            section {
                h2 { (self.step.subquestion) }
                @if let Some(step) = pending { p { (step_state(step.state)) } }
                @if !self.part.claims.is_empty() {
                    ul { @for claim in &self.part.claims { li { (self.claim(claim)) } } }
                }
                @for lack in lacks { p { (ui::line_with(Line::Missing, &reason(lack))) } }
                @if self.step.capability_id == Capability::Directory { (self.companies()) }
            }
        })
    }

    fn of_step(&self) -> impl Iterator<Item = &Observation> {
        let own = &self.step.step_id;
        self.told.observations.iter().filter(move |item| item.step_id == *own)
    }

    /// A sentence with the way to what supports it.
    fn claim(&self, claim: &Claim) -> Html {
        let id = &self.sheet.saved.investigation_id;
        let cited: Vec<&Observation> = self
            .of_step()
            .filter(|item| claim.observation_ids.contains(&item.observation_id))
            .collect();
        let (text, leads) = said::read(id, &claim.text, &cited);
        let found = self.of_step().any(|item| !item.kind.is_reading());
        html! {
            (text)
            @if !leads {
                " "
                @match cited.first() {
                    Some(reading) if !found => {
                        a href=(record_href(id, &reading.observation_id)) { "Ver cómo se buscó" }
                    }
                    _ => {
                        a href=(self.sheet.records_href(&self.step.step_id))
                            aria-label={ "Ver los registros de " (self.step.title) } { "Ver los registros" }
                    }
                }
            }
        }
    }

    /// The companies that answer to a name, to go on with the one that somebody recognises.
    fn companies(&self) -> Html {
        let input = &self.told.plan.plan.input;
        let offers = input.subject_nit.is_none()
            && !self.told.run.state.active()
            && self.sheet.changes(self.caller);
        if !offers {
            return html! {};
        }
        let mut seen = BTreeSet::new();
        let found: Vec<(String, &str)> = self
            .of_step()
            .filter(|item| item.kind == Kind::Candidate)
            .filter_map(|item| {
                let number = nit::parse(item.entity.as_ref()?.identifier.as_deref()?)?.base;
                seen.insert(number.clone()).then_some((number, item.label.as_str()))
            })
            .take(OFFERED)
            .collect();
        if found.is_empty() {
            return html! {};
        }
        let path = format!("{HERE}/{}/cambiar", self.sheet.saved.investigation_id);
        let fields = Asked::of(input);
        html! {
            p { "Escoge la empresa que buscas y Traza agrega al plan sus contratos con el Estado." }
            div.row {
                @for (number, name) in &found {
                    a.btn.small href=(fields.clone().about(number, name).without(&path, std::iter::empty())) { (names::company(name)) }
                }
            }
        }
    }
}
