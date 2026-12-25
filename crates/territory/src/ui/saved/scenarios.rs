//! A calculated scenario: its result, the sum behind it, where every number comes from and how
//! far the result moves when one of them is not what it was thought to be.

use std::str::FromStr as _;

use rust_decimal::{Decimal, prelude::ToPrimitive as _};
use traza_kit::time::date;
use traza_web::{
    Html, Req, html,
    ui::{self, Column, cell, chart::Chart},
};

use super::super::scenarios::words;
use crate::scenario::{Evaluation, Exact, Input, Origin, Scenario, Swing, Template};

/// The scenario inside a case, below the title of its evidence.
pub fn draw(of: &Evaluation, evidence: &str) -> Html {
    html! {
        div.stack {
            (headline(of))
            (details(of, |title| html! { h3 { (title) } }))
        }
        @if let Some(case) = current_case() {
            p {
                a href=(crate::address("/scenarios/abrir", &[("caso", &case), ("escenario", evidence)])) {
                    "Probar otros números o corregirlo"
                }
            }
        }
    }
}

/// The case whose page is being drawn.
fn current_case() -> Option<String> {
    let req = Req::current()?;
    let case = req.path.strip_prefix("/cases/")?.split('/').next()?;
    (!case.is_empty()).then(|| case.to_owned())
}

/// The result and what it is about.
pub fn headline(of: &Evaluation) -> Html {
    let scenario = &of.request;
    html! {
        // A result can have up to 28 digits.
        div.stack.tight style="overflow-wrap:anywhere" {
            (ui::figures([(words::result(scenario, &of.result), words::meaning(scenario.template))]))
            div style="--col:10.5rem" { (about(scenario)) }
        }
    }
}

/// Everything behind a result, with the headings the page needs.
pub fn details(of: &Evaluation, heading: impl Fn(&str) -> Html) -> Html {
    let scenario = &of.request;
    html! {
        div.stack {
            section {
                (heading("La cuenta"))
                p { (scenario.template.formula()) }
                p.big { (words::sum(of)) " = " strong { (words::result(scenario, &of.result)) } }
            }
            @if scenario.template == Template::DeliveredCost {
                section { (heading("De qué se compone")) (parts(of)) }
            }
            section { (heading("Con qué números")) (inputs(scenario)) }
            section { (heading("Cuánto cambia el resultado")) (moves(of)) }
            section { (heading("Lo que este resultado no dice")) (limits()) }
            (ui::more("Valor exacto y precisión", ui::facts_lines([
                ("Resultado sin redondear", html! { (words::exact(&of.result)) }),
                ("Cómo se calcula", html! {
                    "Con 28 cifras significativas. Si la siguiente es un 5 exacto, se redondea hacia la cifra par."
                }),
            ])))
        }
    }
}

fn about(scenario: &Scenario) -> Html {
    let scope = &scenario.scope;
    let mut facts = vec![
        ("Lugar", html! { (scope.geography) }),
        ("Sobre qué", html! { (scope.universe) }),
        ("Periodo", html! { (date(scope.period_start)) " a " (date(scope.period_end)) }),
        ("Datos al", html! { (date(scope.as_of)) }),
    ];
    if let (Some(basis), Some(part)) = (scenario.area_basis, &scenario.area_eligibility) {
        facts.push(("Área", html! { (basis.label()) small { (part) } }));
    }
    if let Some(place) = &scenario.delivery_basis {
        facts.push(("Entrega", html! { (place) }));
    }
    ui::facts(facts)
}

/// What each cost adds to one unit, from the largest to the smallest.
fn parts(of: &Evaluation) -> Html {
    let scenario = &of.request;
    let units = scenario.input("units").map_or(Exact::ONE, |input| input.value.get());
    let mut parts: Vec<(String, Exact)> = scenario
        .costs()
        .iter()
        .filter_map(|cost| {
            let share = cost.amount.value.get().over(units)?;
            Some((words::name(scenario, &cost.cost_id), share))
        })
        .collect();
    parts.sort_by_key(|(_, share)| std::cmp::Reverse(*share));
    let most = parts.first().map_or(0.0, |(_, share)| number(&share.to_string()));
    let rows: Vec<_> = parts
        .into_iter()
        .map(|(name, share)| {
            let digits = share.to_string();
            let long = if most > 0.0 { number(&digits) / most * 100.0 } else { 0.0 };
            (name, None, long, words::result(scenario, &digits))
        })
        .collect();
    ui::figure_list(&rows)
}

/// For drawing only. Every written figure comes from the exact digits.
fn number(digits: &str) -> f64 {
    Decimal::from_str(digits).ok().and_then(|value| value.to_f64()).unwrap_or_default()
}

/// Every number with its origin and its reason.
fn inputs(scenario: &Scenario) -> Html {
    let rows = scenario.keys().filter_map(|key| {
        let input = scenario.input(key)?;
        let cost = scenario.costs().iter().find(|cost| *cost.cost_id == *key);
        Some(vec![
            cell(html! {
                div {
                    strong { (words::name(scenario, key)) }
                    @if let Some(cost) = cost { small { (words::taxes(scenario, cost)) } }
                }
            }),
            cell(words::given(scenario, input.unit, input.value)),
            cell(words::source(input.origin)),
            cell(html! { div { (input.explanation) (reference(scenario, input)) } }),
        ])
    });
    let columns =
        [Column::new("Dato"), Column::num("Valor"), "De dónde sale".into(), "Por qué".into()];
    html! { (ui::table(columns).label("Datos y supuestos").rows(rows)) }
}

/// Where a number can be checked and what limits it.
fn reference(scenario: &Scenario, input: &Input) -> Html {
    let scope = &scenario.scope;
    let whole = input.valid_from <= scope.period_start && input.valid_until >= scope.period_end;
    let other = |own: &str, all: &str| (own != all).then(|| own.to_owned());
    let place = other(&input.geography, &scope.geography);
    let group = other(&input.universe, &scope.universe);
    html! {
        @if let (Some(source), Some(version)) = (&input.source_id, &input.source_revision) {
            small { (source) ", " (version) }
        }
        @if input.origin != Origin::Assumption {
            small {
                "Se revisa en "
                @if input.locator.starts_with("https://") {
                    a href=(input.locator) target="_blank" rel="noopener noreferrer" { (input.locator) }
                } @else { (input.locator) }
            }
        }
        @if place.is_some() || group.is_some() {
            small {
                "Habla de "
                (place.into_iter().chain(group).collect::<Vec<_>>().join(", "))
            }
        }
        @if !whole {
            small { "Vale del " (date(input.valid_from)) " al " (date(input.valid_until)) }
        }
    }
}

/// One line for each number with a least and a greatest value, the one that matters most first.
fn moves(of: &Evaluation) -> Html {
    let scenario = &of.request;
    let mut swings: Vec<(&Swing, f64, f64)> = of
        .sensitivity
        .iter()
        .map(|swing| {
            let (one, other) = (number(&swing.low_result), number(&swing.high_result));
            (swing, one.min(other), one.max(other))
        })
        .collect();
    swings.sort_by(|a, b| (b.2 - b.1).total_cmp(&(a.2 - a.1)));
    let Some((most, ..)) = swings.first() else {
        return html! {
            p {
                "Ningún dato tiene un mínimo y un máximo. Ponlos en los que menos conoces y aquí verás "
                "cuál mueve más el resultado."
            }
        };
    };
    let doubtful =
        scenario.input(&most.input_key).is_some_and(|input| input.origin == Origin::Assumption);
    let rows: Vec<(String, f64, f64, f64)> = swings
        .iter()
        .map(|(swing, low, high)| (ranged(scenario, swing), *low, number(&of.result), *high))
        .collect();
    let format = |value: f64| words::short(scenario, &digits(value));
    let chart = Chart {
        title: "Resultado con el mínimo y el máximo de cada dato",
        note: "La marca es el resultado con tus números. Se mueve un dato a la vez y los demás quedan quietos.",
        axis: "Dato",
        format: &format,
    };
    html! {
        div.stack.tight {
            p {
                "El dato que más lo mueve es " strong { (words::name(scenario, &most.input_key)) } "."
                @if doubtful { " Es un supuesto, así que conviene averiguarlo primero." }
            }
            (chart.ranges(["El más bajo", "Con tus números", "El más alto"], &rows))
        }
    }
}

/// `Ocupación, entre 40 y 70 %`.
fn ranged(scenario: &Scenario, swing: &Swing) -> String {
    let name = words::name(scenario, &swing.input_key);
    words::between(scenario, &swing.input_key)
        .map_or_else(|| name.clone(), |ends| format!("{name}, {ends}"))
}

/// Digits of a number that is only drawn.
fn digits(value: f64) -> String {
    Decimal::from_f64_retain(value)
        .map_or_else(String::new, |value| value.round_dp(6).normalize().to_string())
}

fn limits() -> Html {
    html! {
        ul {
            li { "No es una demanda medida ni un pronóstico. Depende de los datos y supuestos de arriba." }
            li { "Traza no ha comprobado las fuentes que se citan." }
            li { "El mínimo y el máximo no son un margen de error ni dicen qué tan probable es cada resultado." }
        }
    }
}
