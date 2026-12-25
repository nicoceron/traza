//! The approved plan with its earlier versions, the runs it had and what happened in the one
//! that is open.

use serde::Deserialize;
use traza_kit::{Result, time, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, cell},
};

use super::{HERE, address, sentences, sheet::Sheet, state};
use crate::{
    plan::Unsupported,
    run::{Entry, Happened},
    store::{self, PlanVersion, RUN},
    words,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/investigations/{id}/plan", plan)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    run: Option<String>,
    version: Option<i64>,
}
unchecked!(Asked);

async fn plan(caller: Caller, Path(id): Path<String>, Query(asked): Query<Asked>) -> Out<Page> {
    let (sheet, plan) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &id, asked.run.as_deref())?;
        // Without a version, the plan that the open run followed.
        let version = asked.version.or(sheet.told.as_ref().map(|told| told.run.plan_version));
        let plan = store::plan(tx, &id, version)?;
        Ok((sheet, plan))
    })?;
    let last = sheet.saved.latest_plan_version;
    let events = sheet.told.as_ref().map(|told| told.run.events.as_slice()).unwrap_or_default();
    Ok(sheet.page(html! {
        (sheet.tabs())
        div.row.between {
            p {
                @if last > 1 { "Versión " (plan.version) " de " (last) ". " }
                "Lo aprobó " (sheet.names.of(&plan.approved_by)) " el " (time::moment(plan.approved_at)) "."
            }
            @if caller.can(RUN) { (ui::btn(&format!("{HERE}/{id}/cambiar"), "Cambiar el plan")) }
        }
        (steps(&plan))
        @if !plan.plan.unsupported.is_empty() { (left_out(&plan.plan.unsupported)) }
        @if !sheet.saved.runs.is_empty() { (runs(&sheet)) }
        @if last > 1 { (versions(&sheet, plan.version)) }
        @if !events.is_empty() { (history(&sheet, events)?) }
    }))
}

fn steps(plan: &PlanVersion) -> Html {
    let steps = &plan.plan.steps;
    let mut limits: Vec<&str> = Vec::new();
    for limit in steps.iter().flat_map(|step| &step.limitations) {
        if !limits.contains(&limit.as_str()) {
            limits.push(limit);
        }
    }
    html! {
        section {
            h2 { "Lo que se consulta" }
            ol.items {
                @for step in steps {
                    li { div { h3 { (step.subquestion) } p { (words::sources(step)) } } }
                }
            }
        }
        @if !limits.is_empty() {
            (ui::more("Lo que estas consultas no pueden decir", sentences(&limits)))
        }
    }
}

fn left_out(items: &[Unsupported]) -> Html {
    html! {
        section {
            h2 { "Lo que quedó por fuera" }
            ul.items {
                @for item in items { li { div { h3 { (item.label) } p { (item.reason) } } } }
            }
        }
    }
}

fn versions(sheet: &Sheet, open: i64) -> Html {
    let (id, last) = (&sheet.saved.investigation_id, sheet.saved.latest_plan_version);
    // The one that the page shows by itself.
    let usual = sheet.saved.runs.first().map_or(last, |run| run.plan_version);
    let href = |version: i64| {
        let number = if version == usual { String::new() } else { version.to_string() };
        address(&format!("{HERE}/{id}/plan"), [("version", number)])
    };
    html! {
        section {
            h2 { "Versiones del plan" }
            ul role="list" {
                @for version in (1..=last).rev().take(20) {
                    li {
                        a href=(href(version)) aria-current=[(version == open).then_some("true")] {
                            "Versión " (version) @if version == last { ", la actual" }
                        }
                    }
                }
            }
        }
    }
}

fn runs(sheet: &Sheet) -> Html {
    let id = &sheet.saved.investigation_id;
    let rows = sheet.saved.runs.iter().enumerate().map(|(at, run)| {
        // The pages show the last one by themselves.
        let earlier = if at == 0 { "" } else { &run.run_id };
        let href = address(&format!("{HERE}/{id}"), [("run", earlier)]);
        vec![
            cell(html! { a href=(href) { (time::moment(run.created_at)) } }),
            cell(state(run.state)),
            cell(sheet.names.of(&run.created_by)),
            cell(html! { "Versión " (run.plan_version) }),
        ]
    });
    html! {
        section {
            h2 { "Veces que se consultó" }
            (ui::table(["Cuándo", "Cómo terminó", "Quién la empezó", "Plan"]).label("Veces que se consultó").rows(rows))
        }
    }
}

fn history(sheet: &Sheet, events: &[Entry]) -> Result<Html> {
    let steps = sheet.told.as_ref().map(|told| &told.run);
    let title = |entry: &Entry| {
        let step = entry.step_id.as_deref().and_then(|id| steps?.step(id));
        step.map(|step| step.title.clone())
    };
    let entry = |entry: &Entry| {
        let who = (entry.event_type != Happened::Claimed
            && entry.event_type != Happened::Completed)
            .then(|| sheet.names.of(&entry.actor_id));
        let detail = title(entry).or(who.map(|name| name.to_string()));
        (entry.at, html! { (entry.event_type.label()) }, detail.map(|text| html! { (text) }))
    };
    let entries: Vec<_> = events.iter().rev().map(entry).collect();
    Ok(ui::more("Qué pasó en esta consulta", ui::history(&entries)))
}
