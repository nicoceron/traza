//! Two kept scenarios side by side: both results, their difference when it means something and
//! only what is not the same in each.

use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Result, Str, fmt::int, text::excerpt, time::date, unchecked};
use traza_web::{
    Caller, Html, Page, html,
    ui::{self, Choice, Column, Tone, cell},
};

use super::{
    kept::{Found, Reference, latest},
    page, words,
};
use crate::{
    address,
    scenario::{AreaBasis, Difference, Exact, Scenario, difference},
    ui::{notice, told_apart},
};

pub fn href(base: &Reference, other: &Reference) -> String {
    address("/scenarios/comparar", &[("base", &base.to_string()), ("con", &other.to_string())])
}

/// What the second result gives beside the first: `$ 490 más, un 14 %` or `lo mismo`. `None`
/// when they cannot be subtracted.
pub fn change(of: &Difference) -> Option<String> {
    let delta = of.delta.as_deref()?;
    let (digits, more) = match delta.strip_prefix('-') {
        Some(digits) => (digits, "menos"),
        None => (delta, "más"),
    };
    let amount: Exact = digits.parse().ok()?;
    if amount.is_zero() {
        return Some("lo mismo".into());
    }
    let text = format!("{} {more}", words::short(&of.candidate.request, digits));
    let share =
        of.baseline.result.parse().ok().and_then(|base| amount.times(Exact::HUNDRED).over(base));
    Some(match share {
        Some(share) => format!("{text}, un {} %", words::share(&share.to_string())),
        None => text,
    })
}

/// Why two results are not subtracted.
pub fn reasons(of: &Difference) -> Html {
    ui::note(
        Tone::Warn,
        "Los dos resultados no se pueden restar",
        html! {
            ul { @for reason in &of.reasons { li { (reason.label()) } } }
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Pair {
    base: Option<Str<3, 400>>,
    con: Option<Str<3, 400>>,
}
unchecked!(Pair);

impl Pair {
    pub fn show(self, caller: &Caller) -> Result<Page> {
        let cases = caller.get::<Cases>();
        caller.read(|tx| {
            let list = latest(tx, cases)?;
            let (Some(base), Some(other)) = (&self.base, &self.con) else {
                return Ok(ask(&list, self.base.as_deref(), false));
            };
            if **base == **other {
                return Ok(ask(&list, Some(base), true));
            }
            let open = |text: &str| Reference::parse(text)?.open(tx, cases);
            let (base, other) = (open(base)?, open(other)?);
            let found = difference(&base.selected.result, &other.selected.result)?;
            let sides = [&base, &other].map(|kept| Side {
                href: kept.href(),
                title: kept.selected.result.request.title.to_string(),
                case: kept.selected.work.title.to_string(),
                revision: kept.reference.revision,
            });
            let swapped = href(&other.reference, &base.reference);
            Ok(page("Comparar dos escenarios")
                .actions(ui::btn(&swapped, "Intercambiar el orden"))
                .body(beside_each_other(&found, &sides)))
        })
    }
}

/// Where each scenario of a comparison comes from.
struct Side {
    href: String,
    title: String,
    case: String,
    revision: i64,
}

fn beside_each_other(of: &Difference, sides: &[Side; 2]) -> Html {
    let results = [&of.baseline, &of.candidate];
    let differ = differences(of);
    // A corrected scenario usually keeps its name.
    let alike = sides[0].title == sides[1].title;
    let names = if alike {
        ["El primero", "El segundo"]
    } else {
        sides.each_ref().map(|side| side.title.as_str())
    };
    html! {
        div.stack {
            div.cols style="--col:16rem;overflow-wrap:anywhere" {
                @for (index, (side, result)) in sides.iter().zip(results).enumerate() {
                    section {
                        h2 { a href=(side.href) { (side.title) } }
                        (ui::figures([(words::result(&result.request, &result.result), words::meaning(result.request.template))]))
                        p.muted {
                            @if index == 0 { "Es la base. " }
                            "Está en el caso " (side.case) ", versión " (side.revision) "."
                        }
                    }
                }
                @if let Some(change) = change(of) {
                    section { h2 { "La diferencia" } p.big { "El segundo da " strong { (change) } "." } }
                }
            }
            @if !of.comparable { (reasons(of)) }
            section {
                h2 { "Lo que cambia entre los dos" }
                @if differ.is_empty() { p { "Nada. Tienen los mismos datos." } }
                @else {
                    (ui::table([Column::new("Dato"), Column::new(names[0]), Column::new(names[1])])
                        .label("Lo que cambia entre los dos")
                        .rows(differ.into_iter().map(|(name, left, right)| vec![cell(name), cell(left), cell(right)])))
                }
            }
            p.muted { "La diferencia sale de los datos y supuestos de cada uno. No es un cambio que alguien haya medido." }
        }
    }
}

/// Everything two scenarios do not say alike, in the words of the page.
fn differences(of: &Difference) -> Vec<(String, Html, Html)> {
    let (left, right) = (&of.baseline.request, &of.candidate.request);
    let mut rows: Vec<(String, Html, Html)> = Vec::new();
    for (name, value) in scope() {
        let (one, other) = (value(left), value(right));
        if one != other {
            rows.push((name.into(), said(one), said(other)));
        }
    }
    let added = right.keys().filter(|key| left.input(key).is_none());
    for key in left.keys().chain(added) {
        if left.input(key) == right.input(key)
            && words::between(left, key) == words::between(right, key)
        {
            continue;
        }
        let known = if left.input(key).is_some() { left } else { right };
        rows.push((words::name(known, key), number(left, key), number(right, key)));
    }
    rows
}

type Said = (&'static str, fn(&Scenario) -> Option<String>);

fn scope() -> [Said; 11] {
    [
        ("Cálculo", |of| Some(of.template.label().into())),
        ("Pregunta", |of| Some(of.scope.question.to_string())),
        ("Lugar", |of| Some(of.scope.geography.to_string())),
        ("Sobre qué", |of| Some(of.scope.universe.to_string())),
        ("Periodo", |of| {
            Some(format!("{} a {}", date(of.scope.period_start), date(of.scope.period_end)))
        }),
        ("Datos al", |of| Some(date(of.scope.as_of))),
        ("Área que se conoce", |of| of.area_basis.map(AreaBasis::label).map(Into::into)),
        ("Qué parte se pinta", |of| of.area_eligibility.as_ref().map(ToString::to_string)),
        ("Moneda", |of| of.currency.as_deref().map(|code| words::currency_name(code).into())),
        ("Unidad que se entrega", |of| of.delivered_unit.as_ref().map(ToString::to_string)),
        ("Entrega", |of| of.delivery_basis.as_ref().map(ToString::to_string)),
    ]
}

fn said(value: Option<String>) -> Html {
    html! { @match value { Some(value) => (value), None => span.muted { "No aplica" } } }
}

fn number(of: &Scenario, key: &str) -> Html {
    let Some(input) = of.input(key) else { return html! { span.muted { "No lo usa" } } };
    html! {
        div {
            strong { (words::given(of, input.unit, input.value)) }
            small { (words::source(input.origin)) ". " (input.explanation) }
            @if let Some(ends) = words::between(of, key) { small { "Puede estar " (ends) } }
        }
    }
}

fn choices<'a>(list: impl Iterator<Item = &'a Found>) -> Vec<Choice> {
    told_apart(list.map(|one| {
        let scenario = &one.result.request;
        let result = words::result(scenario, &one.result.result);
        let name = format!("{}, {result}", excerpt(&scenario.title, 50));
        (one.reference.to_string(), name, one.at)
    }))
}

/// Chooses a scenario of another case to put beside `own`.
pub fn beside(own: &Reference, list: &[Found]) -> Html {
    let others = choices(list.iter().filter(|one| one.reference.case != own.case));
    html! {
        @if !others.is_empty() {
            section {
                h2 { "Comparar con el de otro caso" }
                form.fields method="get" action="/scenarios/comparar" {
                    (ui::hidden("base", own))
                    (ui::select("con", "Escenario guardado", others))
                    div.row { button.btn type="submit" { "Comparar" } }
                }
            }
        }
    }
}

/// Chooses both sides of a comparison. `same` says that the person chose one twice.
fn ask(list: &[Found], base: Option<&str>, same: bool) -> Page {
    let page = page("Comparar dos escenarios");
    if list.len() < 2 {
        return page.body(ui::empty(
            "Hacen falta dos escenarios guardados",
            format!(
                "Tienes {}. Calcula otro y guárdalo en un caso para compararlos.",
                int(list.len() as i64)
            ),
            ui::main_btn("/scenarios", "Calcular un escenario"),
        ));
    }
    page.lead("El primero es la base. La diferencia es cuánto más o cuánto menos da el segundo.")
        .body(html! {
            div.stack {
                @if same {
                    (notice(Tone::Warn, "Elegiste el mismo escenario dos veces.", "Elige otro para compararlo."))
                }
                form.fields method="get" action="/scenarios/comparar" {
                    (ui::select("base", "Primer escenario", choices(list.iter())).value(base.unwrap_or_default()))
                    (ui::select("con", "Segundo escenario", choices(list.iter())))
                    (ui::submit("Comparar"))
                }
            }
        })
}
