//! The decision, what it still needs and who may take it.

use std::collections::BTreeSet;

use chrono::NaiveDate;
use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Error, List, Note, Str, Text, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, on_paper, options,
    ui::{self, Tone},
};

use super::{Sheet, back, desk::Desk, words};
use crate::{
    Cases, Readiness, Undone, rules,
    work::{Alternative, Alternatives, Decision, Disposition, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases/{case}/decision", decision).form("/cases/{case}/decision", decide)
}

async fn decision(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (desk, ready, involved, undone) = caller.read(|tx| {
        let desk = Desk::open(tx, &case, cases)?;
        let involved = involved(tx, &desk.work)?;
        let waits = desk.work.content.decision.disposition == Disposition::Pending;
        let undone = if waits { cases.undone(tx, &case)? } else { None };
        Ok((desk, cases.readiness(tx, &case)?, involved, undone))
    })?;
    let reach = Reach::of(&caller, &involved);
    let approved = desk.work.content.decision.in_force(time::today());
    let needs = needs(&desk, cases, &ready, approved);
    Ok(desk.page(html! {
        div.split[!approved || needs.is_some()] {
            div.stack {
                (current(&desk))
                @if let Some(undone) = &undone { (before(&desk, undone)) }
                @if caller.can("case:write") { (editor(&desk, reach)) }
            }
            @if !approved || needs.is_some() {
                aside.stack {
                    @if let Some(needs) = needs { (needs) }
                    @if !approved && !on_paper() { (approvers(&desk, &involved, reach)) }
                }
            }
        }
    }))
}

/// Everyone who had a part in what is decided, and so cannot approve it.
pub(super) fn involved(tx: &Tx, work: &Revision) -> traza_kit::Result<BTreeSet<String>> {
    let mut people = match rules::preparers(tx, work) {
        // Saving an approval explains this limit and how to get past it.
        Err(error) if error.is("WORK_REVIEW_HISTORY_LIMIT") => BTreeSet::new(),
        found => found?,
    };
    people.insert(work.content.owner.to_string());
    Ok(people)
}

/// How far this person may go. The rules check it again when the decision is saved.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Reach {
    /// Without the reviewer role a case can only wait or ask for more.
    Wait,
    /// Whoever prepared the case may reject it, but not approve it.
    Reject,
    Approve,
}

impl Reach {
    fn of(caller: &Caller, involved: &BTreeSet<String>) -> Self {
        match (caller.can("case:review"), involved.contains(&caller.viewer.principal)) {
            (false, _) => Self::Wait,
            (true, true) => Self::Reject,
            (true, false) => Self::Approve,
        }
    }

    fn allows(self, decision: Disposition) -> bool {
        match decision {
            Disposition::Pending | Disposition::NeedsInformation => true,
            Disposition::Declined => self != Self::Wait,
            Disposition::Approved | Disposition::Conditional => self == Self::Approve,
            Disposition::Expired => false,
        }
    }
}

/// Who can take the decision this person cannot.
fn approvers(sheet: &Sheet, involved: &BTreeSet<String>, reach: Reach) -> Html {
    let able: Vec<_> = sheet
        .people
        .iter()
        .filter(|person| person.human() && person.can("case:review"))
        .filter(|person| !involved.contains(&person.principal_id))
        .map(|person| person.name.as_str())
        .collect();
    html! {
        section {
            h2 { "Quién puede aprobar" }
            @if reach == Reach::Approve {
                p { "Tú puedes aprobarlo, porque no participaste en prepararlo." }
            } @else if able.is_empty() {
                p { "Nadie más en el espacio puede aprobarlo. " a href="/team" { "Agrega a alguien con rol de revisión" } "." }
            } @else {
                p { "Quien preparó el caso no lo aprueba. Lo puede hacer " (list(&able)) "." }
                p { a href=(sheet.href("tareas")) { "Pídeselo con una tarea" } }
            }
        }
    }
}

/// `Ana, Luis o Marta`, and how many more there are.
fn list(names: &[&str]) -> String {
    match names {
        [] => String::new(),
        [one] => (*one).to_owned(),
        [first @ .., last] if names.len() <= 5 => format!("{} o {last}", first.join(", ")),
        _ => format!("{} u otras {} personas", names[..4].join(", "), names.len() - 4),
    }
}

fn current(sheet: &Sheet) -> Html {
    let work = &sheet.work;
    let decision = &work.content.decision;
    if decision.disposition == Disposition::Pending {
        return html! { @if on_paper() { p { "Nadie la había registrado." } } };
    }
    let expired = decision.disposition == Disposition::Expired;
    html! {
        section id="actual" {
            h2 { "Decisión actual" }
            (words::disposition(decision.disposition))
            p { (decision.rationale) }
            (ui::facts([
                (if expired { "La registró" } else { "Decidió" }, html! { @match &work.decision_by { Some(id) => (sheet.names.of(id)), None => "Sin registro" } }),
                ("Cuándo", html! { @match work.decision_at { Some(at) => (time::moment(at)), None => "Sin fecha" } }),
                (if expired { "Venció" } else { "Vence" }, html! { @match decision.expires_on { Some(day) => (time::date(day)), None => "Sin vencimiento" } }),
            ]))
            @if !decision.conditions.is_empty() { h3 { "Condiciones" } p { (decision.conditions) } }
            (considered(&decision.alternatives))
        }
    }
}

/// The decision that no longer counts, and why.
fn before(sheet: &Sheet, undone: &Undone) -> Html {
    let decision = &undone.work.content.decision;
    let who = undone.work.decision_by.as_ref().map(|id| sheet.names.of(id));
    let why = undone.reason.as_deref().map(words::reopened);
    let version = sheet.href(&format!("historial/{}", undone.work.revision));
    html! {
        section {
            h2 { "La decisión vuelve a estar pendiente" }
            p {
                @match why { Some(why) => { (why) "." }, None => "Alguien la dejó pendiente otra vez." }
                " Antes quedó «" (decision.disposition.label()) "»"
                @if let Some(who) = who { ", por decisión de " (who) }
                ". " a href=(version) { "Ver cómo estaba" }
            }
        }
    }
}

fn considered(alternatives: &Alternatives) -> Html {
    match alternatives {
        Alternatives::Listed(items) if items.is_empty() => html! {},
        Alternatives::Text(text) if text.is_empty() => html! {},
        Alternatives::Text(text) => html! { h3 { "Alternativas" } p { (text) } },
        Alternatives::Listed(items) => html! {
            h3 { "Alternativas que se descartaron" }
            (ui::table(["Alternativa", "Por qué se consideró", "Por qué no"]).label("Alternativas que se descartaron").rows(items.iter().map(|item| {
                vec![item.option.as_str().into(), item.rationale.as_str().into(), item.rejected_reason.as_str().into()]
            })))
        },
    }
}

fn needs(sheet: &Sheet, cases: &Cases, ready: &Readiness, approved: bool) -> Option<Html> {
    let gaps = words::gaps(sheet, cases, &ready.approval_gaps);
    if approved && gaps.is_empty() {
        return None;
    }
    Some(html! {
        section {
            h2 { @if approved { "Lo que ya no está al día" } @else { "Antes de aprobar" } }
            @if gaps.is_empty() {
                (ui::note(Tone::Good, "Todo lo obligatorio está al día", "Falta que alguien tome la decisión."))
            } @else {
                ul { @for (text, target) in &gaps { li { a href=(target) { (text) } } } }
            }
        }
    })
}

fn editor(desk: &Desk, reach: Reach) -> Html {
    let current = &desk.work.content.decision;
    let title = match current.disposition {
        Disposition::Pending => "Registrar la decisión",
        Disposition::Expired => "Registrar una nueva decisión",
        _ => "Cambiar la decisión",
    };
    // Whoever cannot repeat the current decision starts from an empty form.
    let blank = Decision::default();
    let form =
        fields(desk, if reach.allows(current.disposition) { current } else { &blank }, reach);
    html! {
        section {
            @if current.disposition.approval() || current.disposition == Disposition::Declined {
                (ui::more(title, form))
            } @else {
                h2 { (title) }
                (form)
            }
        }
    }
}

fn fields(desk: &Desk, decision: &Decision, reach: Reach) -> Html {
    let listed = match &decision.alternatives {
        Alternatives::Listed(items) => items.to_vec(),
        Alternatives::Text(_) => Vec::new(),
    };
    let choices: Vec<_> = options!(Disposition)
        .into_iter()
        .filter(|choice| {
            Disposition::ALL.iter().any(|one| one.as_str() == choice.value && reach.allows(*one))
        })
        .collect();
    desk.long_form("decision", "La decisión", html! {
        @if reach == Reach::Wait { p.muted { "Con tu rol puedes dejarla pendiente o pedir información." } }
        (ui::radios("disposition", "La decisión es", &choices, decision.disposition.as_str()))
        (ui::textarea("rationale", "Por qué").value(&decision.rationale).max(4000).optional()
            .hint("Obligatorio cuando la decisión deja de estar pendiente."))
        // Both belong to an approval, so whoever cannot approve only sees what is already there.
        @if reach == Reach::Approve || !decision.conditions.is_empty() || decision.expires_on.is_some() {
            (ui::textarea("conditions", "Condiciones").value(&decision.conditions).max(4000).optional()
                .hint("Lo que debe cumplirse para mantener la aprobación."))
            (ui::date("expires_on", "Vence el").maybe(decision.expires_on).optional())
        }
        fieldset {
            legend { "Alternativas que descartaste" }
            div.stack.tight id="alternativas" {
                template { (row(None)) }
                @for item in &listed { (row(Some(item))) }
            }
            button.btn.small type="button" data-add="#alternativas" { "Agregar alternativa" }
        }
        (ui::submit("Guardar decisión"))
    })
}

fn row(item: Option<&Alternative>) -> Html {
    let value = |pick: fn(&Alternative) -> &str| item.map(pick).unwrap_or_default().to_owned();
    html! {
        div.stack.tight data-item {
            (ui::text("option[]", "Alternativa").value(value(|a| &a.option)).max(300))
            (ui::text("reason[]", "Por qué la consideraste").value(value(|a| &a.rationale)).max(1000))
            (ui::text("rejected[]", "Por qué no").value(value(|a| &a.rejected_reason)).max(1000))
            div { button.btn.small.quiet type="button" data-remove { "Quitar alternativa" } }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decide {
    revision: i64,
    disposition: Disposition,
    #[serde(default)]
    rationale: Note,
    #[serde(default)]
    conditions: Note,
    expires_on: Option<NaiveDate>,
    #[serde(default, rename = "option[]")]
    option: Vec<Str<0, 300>>,
    #[serde(default, rename = "reason[]")]
    reason: Vec<Str<0, 1000>>,
    #[serde(default, rename = "rejected[]")]
    rejected: Vec<Str<0, 1000>>,
}
unchecked!(Decide);

impl Decide {
    fn alternatives(&self) -> traza_kit::Result<Alternatives> {
        let required = |field: &str| Error::validation(Some(field.into()), "FIELD_REQUIRED");
        let mut items = Vec::new();
        for (index, option) in self.option.iter().enumerate().filter(|(_, text)| !text.is_empty()) {
            let text = |list: &[Str<0, 1000>], field: &str| {
                let value = list.get(index).filter(|text| !text.is_empty());
                value.map(|text| Text::clip(&**text)).ok_or_else(|| required(field))
            };
            items.push(Alternative {
                option: Str::clip(&**option),
                rationale: text(&self.reason, "reason[]")?,
                rejected_reason: text(&self.rejected, "rejected[]")?,
            });
        }
        Ok(Alternatives::Listed(List::new(items).map_err(crate::full("alternativas"))?))
    }
}

async fn decide(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Decide>,
) -> Out<Response> {
    let alternatives = form.alternatives()?;
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |prior, content| {
            // Early versions kept alternatives as text; an untouched form leaves them alone.
            let kept = &prior.content.decision.alternatives;
            let untouched =
                matches!(&alternatives, Alternatives::Listed(items) if items.is_empty());
            let alternatives = match kept {
                Alternatives::Text(text) if untouched && !text.is_empty() => kept.clone(),
                _ => alternatives,
            };
            content.decision = Decision {
                disposition: form.disposition,
                rationale: form.rationale,
                alternatives,
                conditions: form.conditions,
                expires_on: form.expires_on,
            };
            Ok(())
        })
    })?;
    Ok(back(&case, "decision#actual", "Decisión guardada"))
}
