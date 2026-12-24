//! The decision, what it still needs and who may take it.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Error, List, Note, Str, Text, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Tone},
};

use super::{Sheet, back, words};
use crate::{
    Cases, Readiness,
    work::{Alternative, Alternatives, Decision, Disposition, Kind},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/cases/{case}/decision", decision).form("/cases/{case}/decision", decide)
}

async fn decision(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, ready) =
        caller.read(|tx| Ok((Sheet::open(tx, &case, cases)?, cases.readiness(tx, &case)?)))?;
    Ok(sheet.page(html! {
        div.split {
            div.stack {
                (current(&sheet))
                @if caller.can("case:write") { (editor(&sheet)) }
            }
            aside.stack { (needs(&sheet, cases, &ready)) }
        }
    }))
}

fn current(sheet: &Sheet) -> Html {
    let work = &sheet.work;
    let decision = &work.content.decision;
    if decision.disposition == Disposition::Pending {
        return html! {};
    }
    html! {
        section {
            h2 { "Decisión actual" }
            (words::disposition(decision.disposition))
            p { (decision.rationale) }
            (ui::facts([
                ("Decidió", html! { @match &work.decision_by { Some(id) => (sheet.names.of(id)), None => "Sin registro" } }),
                ("Cuándo", html! { @match work.decision_at { Some(at) => (time::moment(at)), None => "Sin fecha" } }),
                ("Vence", html! { @match decision.expires_on { Some(day) => (time::date(day)), None => "Sin vencimiento" } }),
            ]))
            @if !decision.conditions.is_empty() { h3 { "Condiciones" } p { (decision.conditions) } }
            (considered(&decision.alternatives))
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
            (ui::table(["Alternativa", "Por qué se consideró", "Por qué no"]).rows(items.iter().map(|item| {
                vec![item.option.as_str().into(), item.rationale.as_str().into(), item.rejected_reason.as_str().into()]
            })))
        },
    }
}

fn needs(sheet: &Sheet, cases: &Cases, ready: &Readiness) -> Html {
    let work = &sheet.work;
    if work.kind != Kind::Relationship {
        return html! {
            section {
                h2 { "Antes de decidir" }
                p { "Aprobar pide que otra persona con rol de revisión lea el caso. Quien lo preparó no puede aprobarlo." }
            }
        };
    }
    let mut gaps: Vec<_> =
        ready.approval_gaps.iter().map(|code| words::gap(cases, work, code)).collect();
    gaps.dedup();
    html! {
        section {
            h2 { "Antes de aprobar" }
            @if gaps.is_empty() {
                (ui::note(Tone::Good, "Todo lo obligatorio está al día", "Falta que apruebe alguien que no preparó el caso."))
            } @else {
                ul { @for (text, tab) in &gaps { li { a href=(sheet.href(tab)) { (text) } } } }
            }
        }
    }
}

fn editor(sheet: &Sheet) -> Html {
    let decision = &sheet.work.content.decision;
    let listed = match &decision.alternatives {
        Alternatives::Listed(items) => items.to_vec(),
        Alternatives::Text(_) => Vec::new(),
    };
    let choices: Vec<_> = options!(Disposition)
        .into_iter()
        .filter(|choice| choice.value != Disposition::Expired.as_str())
        .collect();
    html! {
        section {
            h2 { @if decision.disposition == Disposition::Pending { "Registrar la decisión" } @else { "Cambiar la decisión" } }
            (sheet.form("decision", html! {
                (ui::radios("disposition", "La decisión es", &choices, decision.disposition.as_str()))
                (ui::textarea("rationale", "Por qué").value(&decision.rationale).max(4000).optional()
                    .hint("Obligatorio cuando la decisión deja de estar pendiente."))
                (ui::textarea("conditions", "Condiciones").value(&decision.conditions).max(4000).optional()
                    .hint("Lo que debe cumplirse para mantener la aprobación."))
                (ui::date("expires_on", "Vence el").maybe(decision.expires_on).optional())
                fieldset {
                    legend { "Alternativas que descartaste" }
                    div.stack.tight id="alternativas" {
                        template { (row(None)) }
                        @for item in &listed { (row(Some(item))) }
                    }
                    button.btn.small type="button" data-add="#alternativas" { "Agregar alternativa" }
                }
                (ui::submit("Guardar decisión"))
            }))
        }
    }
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
    Ok(back(&case, "decision", "Decisión guardada"))
}
