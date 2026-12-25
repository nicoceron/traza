//! The reports of one case: what keeps them, what would go, and ordering that it goes.

use std::collections::BTreeSet;

use serde::Deserialize;
use traza_db::{Key, Names};
use traza_kit::{Digest, Error, Identifier, Result, error::explain, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice, Mark, Tone},
};

use super::{ROOT, href, last_day, name, page, stays, taken};
use crate::retention::{self, Blocker, CaseReports, Family, Kept, Progress, Reason, Retire};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/lifecycle/informes/{case}", one)
        .form("/lifecycle/informes/{case}", remove)
        .form("/lifecycle/informes/{case}/seguir", again)
}

async fn one(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let (kept, names) = caller.read(|tx| Ok((retention::of_case(tx, &case)?, tx.names()?)))?;
    let due = kept.blockers.is_empty() && !kept.families.is_empty();
    let lead = if kept.families.is_empty() && kept.removals.is_empty() {
        "Este caso no guarda archivos de informes."
    } else if kept.families.is_empty() && kept.removals.iter().any(|one| !one.completed) {
        "Falta terminar de borrar los archivos de sus informes."
    } else if kept.families.is_empty() {
        "Los archivos de sus informes ya se borraron."
    } else if due {
        "Terminó el plazo de este caso. Ya puedes borrar los archivos de sus informes."
    } else {
        "Todavía hay que conservar los informes de este caso."
    };
    let left = html! {
        (unfinished(&case, &kept.removals))
        @if due { (command(&case, &kept, &names)) }
        @else if !kept.families.is_empty() { (reasons(&case, &kept)) (shown(&kept, &names)) }
    };
    let gone = gone(&case, &kept.removals, &names);
    let body = match (kept.families.is_empty(), kept.removals.is_empty()) {
        (false, false) => html! { div.split { div.stack { (left) } aside.stack { (gone) } } },
        (true, true) => ui::empty(
            "No hay nada que borrar",
            "Cuando alguien emita un informe de este caso, aquí verás hasta cuándo se guarda.",
            ui::btn(ROOT, "Ver los otros casos"),
        ),
        _ => html! { div.narrow.stack { (left) (gone) } },
    };
    Ok(page(&kept.title, &case, None).lead(lead).body(body))
}

/// Why nothing can go yet, and where that is decided.
fn reasons(case: &str, kept: &CaseReports) -> Html {
    let until = kept.lifecycle.retain_until;
    let body = html! {
        ul { @for blocker in &kept.blockers { li {
            @match (blocker, until) {
                (Blocker::NotDue, Some(until)) => { "Hay que conservarlo hasta el " (last_day(until)) "." }
                _ => (blocker.label()),
            }
            @if *blocker == Blocker::Held { @for hold in kept.lifecycle.held() { br; "«" (hold.reason) "»" } }
        } } }
        div.row { (ui::small_btn(&format!("/lifecycle/{case}"), "Ver el acceso y la fecha del caso")) }
    };
    ui::notice(Tone::Info, "Todavía no se pueden borrar", body)
}

fn detail(kept: &Kept, names: &Names) -> String {
    // With the time, because two copies of a version may be from the same day.
    let when = time::moment(kept.at);
    let by = names.of(&kept.by);
    match &kept.plan {
        Ok(plan) => {
            let size = plan.family.iter().filter(|one| *one.report_id == *kept.report_id);
            let size = size.flat_map(|one| &one.artifacts).map(|file| file.object.size_bytes).sum();
            format!("{when}, {by}. {}", fmt::bytes(size))
        }
        Err(error) => format!("{when}, {by}. {}", error.message()),
    }
}

/// Every report with its copies below, when nothing can be chosen.
fn shown(kept: &CaseReports, names: &Names) -> Html {
    let row = |copy: bool, one: &Kept| {
        html! {
            li { div { h3 { (name(copy, one.revision)) } p.muted { (detail(one, names)) } } }
        }
    };
    html! {
        section {
            h2 { "Informes que guarda Traza" }
            ul.items { @for family in &kept.families {
                (row(family.is_copy(), &family.report))
                @for copy in &family.copies { (row(true, copy)) }
            } }
            (too_many(kept))
        }
    }
}

fn too_many(kept: &CaseReports) -> Html {
    html! { @if kept.more {
        p.muted { "Se muestran los " (retention::MOST) " más recientes. Al borrarlos aparecen los demás." }
    } }
}

/// A report in the form, with the digest of what the person is looking at.
fn option(copy: bool, one: &Kept, names: &Names) -> Option<Choice> {
    let plan = one.plan.as_ref().ok()?;
    let value = format!("{} {}", one.report_id, plan.sha256);
    Some(Choice::new(value, name(copy, one.revision)).hint(detail(one, names)))
}

fn command(case: &str, kept: &CaseReports, names: &Names) -> Html {
    let all = kept.families.iter().flat_map(|family| {
        let copies = family.copies.iter().map(|copy| (true, copy));
        std::iter::once((family.is_copy(), &family.report)).chain(copies)
    });
    let all: Vec<_> = all.collect();
    let choices: Vec<_> = all.iter().filter_map(|(copy, one)| option(*copy, one, names)).collect();
    let stuck: Vec<_> = all.iter().filter(|(_, one)| one.plan.is_err()).collect();
    let values: Vec<_> = choices.iter().map(|choice| choice.value.as_str()).collect();
    let copies = kept.families.iter().any(|family| !family.copies.is_empty());
    html! {
        @if !stuck.is_empty() {
            (ui::notice(Tone::Warn, "Hay informes que no se pueden borrar todavía", html! {
                ul { @for (copy, one) in stuck { li { (name(*copy, one.revision)) br; (detail(one, names)) } } }
            }))
        }
        @if !choices.is_empty() {
            (ui::form(&href(case, ""), html! {
                (ui::multi("informes", "Elige qué borrar", &choices, &values))
                @if copies { p.hint { "Las copias se borran con su informe. Si solo quieres borrar una copia, deja sin marcar el informe." } }
                (too_many(kept))
                section {
                    h2 { "Qué se borra" }
                    ul {
                        li { "Los cuatro archivos de cada uno. Son sus datos, sus soportes, la página y el PDF." }
                        li { "Los enlaces para leerlos desde afuera. No vuelven a abrir, tampoco si el caso se abre otra vez." }
                    }
                }
                (stays())
                (ui::textarea("reason", "Por qué se borran").min(10).max(1000).placeholder("Terminó el plazo de conservación del caso"))
                (ui::check("sure", "Entiendo qué se borra y qué queda, y que no se puede deshacer", false, None))
                div.row {
                    button.btn.danger type="submit" { "Borrar los archivos" }
                    (ui::link_btn(ROOT, "Volver sin borrar"))
                }
            }))
        }
    }
}

/// Files that could not be erased, and what to do about it.
fn unfinished(case: &str, removals: &[Progress]) -> Html {
    let open: Vec<_> = removals.iter().filter(|one| !one.completed).collect();
    let left: usize = open.iter().map(|one| one.left().count()).sum();
    let codes: BTreeSet<_> = open
        .iter()
        .flat_map(|one| &one.outcomes)
        .filter_map(|one| one.safe_code.as_deref())
        .collect();
    html! { @if left > 0 {
        (ui::notice(Tone::Review, &format!("Falta borrar {}", fmt::count(left as i64, "archivo", "archivos")), html! {
            p { "Nadie puede abrir esos informes, pero sus archivos siguen en el disco. Traza lo vuelve a intentar sola." }
            @for text in codes.into_iter().filter_map(explain) { p { (text) } }
            (ui::form(&href(case, "seguir"), html! { div.row { button.btn.small type="submit" { "Intentar ahora" } } }))
        }))
    } }
}

fn gone(case: &str, removals: &[Progress], names: &Names) -> Html {
    html! { @if !removals.is_empty() {
        section {
            h2 { @if removals.iter().all(|one| one.completed) { "Ya se borraron" } @else { "Alguien los mandó borrar" } }
            ul.items { @for one in removals { li { div {
                h3 { (taken(&one.admission.plan.family)) }
                p.muted { (time::moment(one.admission.created_at)) ", " (names.of(&one.admission.created_by)) }
                @if !one.completed { (ui::mark(Mark::Half, "Sin terminar")) }
            } } } }
            div.row { (ui::small_btn(&href(case, "comprobante"), "Ver el comprobante")) }
        }
    } }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    /// Each one with the digest of what the person saw.
    #[serde(default)]
    informes: Vec<String>,
    reason: Reason,
    #[serde(default)]
    sure: bool,
}
unchecked!(Chosen);

async fn remove(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Chosen>,
) -> Out<Response> {
    let refuse = |field: &str, code| Err(Error::validation(Some(field.into()), code).into());
    if form.informes.is_empty() {
        return refuse("informes", "REPORT_REMOVAL_EMPTY");
    }
    if !form.sure {
        return refuse("sure", "REPORT_REMOVAL_ACKNOWLEDGEMENT_REQUIRED");
    }
    let kept = caller.read(|tx| retention::of_case(tx, &case))?;
    let Some(chosen) = apart(&kept.families, &form.informes) else {
        return refuse("informes", "REPORT_REMOVAL_COPIES");
    };
    let orders = chosen.into_iter().map(|text| order(text, &form.reason, &key));
    let orders = orders.collect::<Result<Vec<_>>>()?;
    let removals = retention::retire(&caller, &orders)?;
    let mut whole = true;
    for removal in &removals {
        // The order is already kept. If this fails, Traza goes on with it later.
        let ended = retention::resume(&caller.app, &caller.actor, &removal.sha256).await;
        whole &= ended.is_ok_and(|progress| progress.completed);
    }
    let count: usize = removals.iter().map(|one| one.plan.artifact_count).sum();
    let message = if whole {
        format!("Se borraron {}", fmt::count(count as i64, "archivo", "archivos"))
    } else {
        "Los informes ya no se pueden abrir, pero falta borrar archivos".into()
    };
    Ok(redirect_with(href(&case, ""), message))
}

/// The chosen reports without the copies that go with their original. `None` when someone kept
/// a copy of a report that is leaving.
fn apart<'a>(families: &[Family], chosen: &'a [String]) -> Option<Vec<&'a str>> {
    let id = |text: &'a str| text.split(' ').next().unwrap_or(text);
    let marked = |report: &str| chosen.iter().any(|text| id(text) == report);
    let leaving = || families.iter().filter(|family| marked(&family.report.report_id));
    let whole = leaving().all(|family| family.copies.iter().all(|copy| marked(&copy.report_id)));
    let inside: Vec<_> =
        leaving().flat_map(|family| &family.copies).map(|copy| copy.report_id.as_str()).collect();
    whole.then(|| {
        chosen.iter().map(String::as_str).filter(|text| !inside.contains(&id(text))).collect()
    })
}

fn order(text: &str, reason: &Reason, key: &Key) -> Result<(Identifier, Retire, Key)> {
    let bad = || Error::validation(Some("informes".into()), "REQUEST_VALIDATION_FAILED");
    let (report, plan) = text.split_once(' ').ok_or_else(bad)?;
    let report = Identifier::new(report).map_err(|_| bad())?;
    let body = Retire {
        plan_sha256: Digest::new(plan).map_err(|_| bad())?,
        confirm_report_id: report.clone(),
        reason: reason.clone(),
    };
    let key = key.part(&report);
    Ok((report, body, key))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

async fn again(
    caller: Caller,
    Path(case): Path<String>,
    Form(_, _): Form<Nothing>,
) -> Out<Response> {
    let kept = caller.read(|tx| retention::of_case(tx, &case))?;
    let mut whole = true;
    for one in kept.removals.iter().filter(|one| !one.completed) {
        let ended = retention::resume(&caller.app, &caller.actor, &one.admission.sha256).await?;
        whole &= ended.completed;
    }
    let message =
        if whole { "Ya se borraron todos los archivos" } else { "Todavía falta borrar archivos" };
    Ok(redirect_with(href(&case, ""), message))
}
