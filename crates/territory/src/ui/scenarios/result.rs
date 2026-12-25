//! A result nobody has saved yet: what it says, other numbers to try and the case that keeps
//! it. The page carries the scenario it was calculated from, so what is saved is exactly what
//! the person saw.

use serde::Deserialize;
use traza_kit::{Check as _, Digest, Error, Identifier, List, Result, Str, unchecked};
use traza_web::{
    Caller, Html, Page, Response, html, redirect_with,
    ui::{self, Tone},
};

use super::{
    compare,
    kept::{Kept, Reference},
    typed::Typed,
    words,
};
use crate::{
    brief::{ADD, Destination, OPEN, keep},
    scenario::{
        Evaluation, Origin, Scenario, difference, evaluate,
        work::{self, Comparison, Revise, SaveScenario, Selector},
    },
    ui::{keep as forms, notice, saved::scenarios as drawn},
};

/// What the numbers were before the person changed them.
pub enum Before<'a> {
    Nothing,
    /// The numbers this page was opened with, before trying others.
    Unsaved(&'a Scenario),
    /// A scenario of a case, and how this one differs from it.
    Kept(&'a Kept, &'a Comparison),
}

/// A scenario written in a page, exactly as it was calculated.
pub fn carried(text: &str) -> Result<Scenario> {
    let unreadable = || {
        Error::invalid(
            "SCENARIO_PAGE_INVALID",
            "La página ya no es válida. Vuelve a abrir el escenario y calcula de nuevo.",
        )
    };
    serde_json::from_str(text).map_err(|_| unreadable())
}

pub fn page(caller: &Caller, of: &Evaluation, before: &Before) -> Result<Page> {
    let scenario = &of.request;
    let written = serde_json::to_string(scenario)?;
    let (base, replaces) = match before {
        Before::Kept(kept, _) => (Some(kept.reference.to_string()), kept.current.is_some()),
        _ => (None, false),
    };
    let change = html! {
        form method="post" action="/scenarios/datos" data-return {
            (ui::hidden("escenario", &written))
            @if let Some(base) = &base { (ui::hidden("base", base)) }
            button.btn type="submit" { "Cambiar los datos" }
        }
    };
    let start = html! {
        (ui::hidden("escenario", &written))
        @if let Some(base) = &base { (ui::hidden("base", base)) }
        @if let Before::Unsaved(first) = before { (ui::hidden("antes", serde_json::to_string(first)?)) }
    };
    let lead = html! { (scenario.scope.question) " " a href="#guardar" { "Ir a guardarlo" } };
    Ok(super::page(&*scenario.title).lead(lead).actions(change).body(html! {
        div.split {
            div.stack {
                (drawn::headline(of))
                (since(of, before)?)
                (another(scenario, &start))
                (drawn::details(of, |title| html! { h2 { (title) } }))
            }
            aside.stack id="guardar" {
                @if let Before::Kept(kept, comparison) = before {
                    (correct(caller, kept, comparison, &written))
                }
                (save(caller, &written, !replaces)?)
            }
        }
    }))
}

/// How far the result moved from the one before.
fn since(of: &Evaluation, before: &Before) -> Result<Html> {
    let found;
    let (difference, was) = match before {
        Before::Nothing => return Ok(html! {}),
        Before::Unsaved(scenario) => {
            found = difference(&evaluate(scenario)?, of)?;
            (&found, "Con los números de antes daba ")
        }
        Before::Kept(_, comparison) => (&comparison.difference, "El escenario guardado dice "),
    };
    let old = &difference.baseline;
    Ok(html! {
        @if old.sha256 == of.sha256 {
            p { "No has cambiado ningún dato." }
        } @else {
            div {
                p {
                    (was) strong { (words::result(&old.request, &old.result)) } ". "
                    @if let Some(change) = compare::change(difference) { "Ahora da " (change) "." }
                }
                @if !difference.comparable { (compare::reasons(difference)) }
            }
        }
    })
}

/// Only the numbers, to see at once what happens with others. `start` says with which scenario
/// they are compared.
pub fn another(scenario: &Scenario, start: &Html) -> Html {
    html! {
        section {
            h2 { "Prueba otros números" }
            form.stack.tight method="post" action="/scenarios/probar" data-return {
                (ui::hidden("_key", traza_db::Key::random().as_str()))
                (start)
                div.cols style="--col:9.5rem;gap:1rem 1.5rem;align-items:end" {
                    @for (key, input) in scenario.keys().filter_map(|key| Some((key, scenario.input(key)?))) {
                        (ui::decimal(&format!("{key}_valor"), &words::measured(scenario, key, input.unit))
                            .value(words::typed(input.value, input.unit)))
                    }
                }
                div.row { button.btn type="submit" { "Calcular con estos números" } }
            }
        }
    }
}

/// The cases that can keep the result. `main` says that saving is what the page is about.
fn save(caller: &Caller, written: &str, main: bool) -> Result<Html> {
    let cases = if caller.can(ADD) { forms::market_cases(caller)? } else { Vec::new() };
    let body = |more: Html| {
        ui::form("/scenarios/guardar", html! { (ui::hidden("escenario", written)) (more) })
    };
    Ok(html! {
        @if caller.can(OPEN) && caller.can(ADD) {
            section {
                h2 { "Guardar en un caso nuevo" }
                p { "El caso toma el nombre, la pregunta y el lugar de este escenario." }
                (body(html! {
                    div.row { button.btn.main[main] type="submit" { "Guardar en un caso nuevo" } }
                }))
            }
        }
        @if !cases.is_empty() {
            section {
                h2 { "Usar un caso que ya tienes" }
                (body(html! {
                    (ui::select("caso", "Caso de mercado", cases))
                    p.muted { "Si el caso ya tenía una decisión, vuelve a quedar pendiente para que la revises con este resultado." }
                    div.row { button.btn type="submit" { "Agregar a ese caso" } }
                }))
            }
        }
        @if !caller.can(ADD) {
            p.muted { "Tu rol permite calcular, no guardar en casos." }
        }
    })
}

/// Replaces the kept scenario, once the person confirms where each changed number comes from.
fn correct(caller: &Caller, kept: &Kept, comparison: &Comparison, written: &str) -> Html {
    let difference = &comparison.difference;
    let scenario = &difference.candidate.request;
    if difference.changed_fields.is_empty() || !caller.can(ADD) {
        return html! {};
    }
    if kept.current.is_none() {
        let more = html! {
            "Alguien lo cambió mientras tanto. " a href=(kept.href()) { "Mira qué hay ahora en el caso" }
            " o guarda este resultado aparte."
        };
        return notice(Tone::Warn, "El caso ya no usa el escenario que corriges.", more);
    }
    html! {
        section {
            h2 { "Guardar la corrección" }
            p {
                "Reemplaza el escenario en el caso " strong { (kept.selected.work.title) } ". "
                "La versión anterior se conserva y la decisión del caso vuelve a quedar pendiente."
            }
            (ui::form("/scenarios/cambiar", html! {
                (ui::hidden("escenario", written))
                (ui::hidden("base", &kept.reference))
                (ui::hidden("vista", &comparison.sha256))
                @if !difference.review_input_keys.is_empty() {
                    fieldset {
                        legend { "Confirma de dónde sale cada dato que cambió" }
                        div.options {
                            @for key in &difference.review_input_keys {
                                label.option {
                                    input type="checkbox" name="confirmado" value=(key) required;
                                    span { (words::name(scenario, key)) (confirmed(scenario, key)) }
                                }
                            }
                        }
                    }
                }
                (ui::submit("Guardar la corrección"))
            }))
        }
    }
}

fn confirmed(scenario: &Scenario, key: &str) -> Html {
    let Some(input) = scenario.input(key) else { return html! {} };
    html! {
        span.hint {
            (words::given(scenario, input.unit, input.value)) ", " (words::inside(words::source(input.origin)))
        }
    }
}

/// A scenario of a page and the case it goes to.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Saving {
    escenario: Str<2, 900_000>,
    /// `case@revision`, when it goes to a case that exists.
    caso: Option<Str<3, 200>>,
}
unchecked!(Saving);

impl Saving {
    pub fn save(self, caller: &Caller, key: &traza_db::Key) -> Result<Response> {
        let scenario = carried(&self.escenario)?;
        let saved = match self.caso.as_deref().map(forms::target).transpose()? {
            None => {
                caller.require(OPEN)?;
                let owner = Identifier::new(&caller.viewer.principal).map_err(Error::internal)?;
                let body = SaveScenario::new(owner, scenario.clone());
                body.check()?;
                work::save(caller, &body, key)?
            }
            Some((id, revision)) => {
                caller.require(ADD)?;
                let evidence = work::evidence(&evaluate(&scenario)?)?;
                keep(caller, &[], &Destination::Case { id, revision }, vec![evidence], key)?
            }
        };
        let kept = work::evidence(&evaluate(&scenario)?)?;
        let own = Selector::of(&saved).find(|one| one.evidence_id == kept.evidence_id);
        let own = own.ok_or_else(|| Error::internal("the saved case has no scenario"))?;
        let href = own.href(&saved.tenant_id, &saved.case_id);
        Ok(redirect_with(href, format!("Escenario guardado en el caso {}", saved.title)))
    }
}

/// A corrected scenario of a page, with what the person confirmed.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Correcting {
    escenario: Str<2, 900_000>,
    base: Str<3, 400>,
    /// Digest of the comparison the page showed.
    vista: Digest,
    #[serde(default)]
    confirmado: Vec<Str<1, 60>>,
}
unchecked!(Correcting);

impl Correcting {
    pub fn save(self, caller: &Caller, key: &traza_db::Key) -> Result<Response> {
        let scenario = carried(&self.escenario)?;
        let reference = Reference::parse(&self.base)?;
        let cases = caller.get::<traza_cases::Cases>();
        let mut reviewed: Vec<String> = self.confirmado.iter().map(ToString::to_string).collect();
        reviewed.sort();
        let kept = caller.read(|tx| reference.clone().open(tx, cases))?;
        let body = Revise {
            baseline: kept.selector,
            scenario,
            preview_sha256: self.vista,
            reviewed_input_keys: List::new(reviewed).map_err(Error::internal)?,
        };
        body.check()?;
        let saved = caller.write(|tx| work::revise(tx, cases, &reference.case, &body, key))?;
        let evidence = work::evidence(&evaluate(&body.scenario)?)?;
        let own = Selector::of(&saved).find(|one| one.evidence_id == evidence.evidence_id);
        let own = own.ok_or_else(|| Error::internal("the saved case has no scenario"))?;
        let href = own.href(&saved.tenant_id, &saved.case_id);
        Ok(redirect_with(
            href,
            "Corrección guardada. La decisión del caso vuelve a estar pendiente",
        ))
    }
}

/// A scenario of a page with other numbers typed over some of its values.
pub fn tried(typed: &Typed, scenario: &Scenario) -> Result<Scenario> {
    let mut form = Typed::fill(scenario);
    for (key, _, input) in scenario.all_inputs() {
        let name = |part: &str| format!("{key}_{part}");
        let value = typed.get(&name("valor"));
        let read = words::read(value, input.unit);
        let read = read.map_err(|code| Error::validation(Some(name("valor")), code))?;
        if read == input.value {
            continue;
        }
        form.set(&name("valor"), words::typed(read, input.unit));
        // A number somebody tries is an assumption, wherever the one before came from.
        form.set(&name("origen"), Origin::Assumption);
        form.set(&name("detalle"), "");
        form.set(&name("motivo"), "Un valor para probar.");
        let bounds = scenario.sensitivity.iter().find(|bounds| *bounds.input_key == *key);
        if let Some(bounds) = bounds {
            form.set(&name("minimo"), words::typed(bounds.low.min(read), input.unit));
            form.set(&name("maximo"), words::typed(bounds.high.max(read), input.unit));
        }
    }
    form.read()
}
