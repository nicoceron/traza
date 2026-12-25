//! Numbers and names of a scenario the way people write them. A share is a percentage on
//! screen and a fraction inside, thousands go with a point and decimals with a comma.

use std::str::FromStr as _;

use rust_decimal::Decimal;
use traza_kit::{fmt, text::slug};
use traza_web::ui::Choice;

use super::super::listed;
use crate::scenario::{
    Amount, Cost, CostKind, Evaluation, Exact, Key, Origin, Scenario, Template, Unit,
};

/// Keeps a unit or the sign of the currency on the line of its number.
const GLUE: char = '\u{a0}';

/// Help under the name of a number of a formula.
pub fn hint(key: &str) -> &'static str {
    match key {
        "area" => "La de los planos o la que mediste.",
        "surface_ratio" => {
            "Cuántos m² se pintan por cada m² de área. Usa 1 si mediste justo lo que se pinta."
        }
        "coats" => "Las que lleva cada superficie.",
        "coverage" => "Está en la ficha técnica. Si lo da por galón, divide por 3,785.",
        "waste" => "Lo que se queda en rodillos, bandejas y retoques.",
        "rooms" => "Las que están en servicio.",
        "operating_days" => "Los que abre dentro del periodo.",
        "occupancy" => "Qué parte de las habitaciones se ocupa en promedio.",
        "load" => "Lo que sale a lavar cada noche por habitación ocupada.",
        "units" => "Las que llegan en buen estado, no las que salen.",
        _ => "",
    }
}

/// The label of the control that asks for a number, with its unit.
pub const fn question(unit: Unit) -> &'static str {
    match unit {
        Unit::SquareMetres => "Cuánto, en m²",
        Unit::SurfaceRatio => "Cuántos m² por m²",
        Unit::Coats => "Cuántas manos",
        Unit::Coverage => "Cuántos m² por litro y mano",
        Unit::Fraction => "Qué porcentaje",
        Unit::Rooms => "Cuántas habitaciones",
        Unit::Days => "Cuántos días",
        Unit::KilosPerNight => "Cuántos kg por noche",
        Unit::Money => "Cuánto cuesta en total",
        Unit::Delivered => "Cuántas",
    }
}

/// Where a number comes from, for someone who did not write it.
pub const fn source(origin: Origin) -> &'static str {
    match origin {
        Origin::Record => "Registro propio",
        Origin::Assumption => "Supuesto",
        Origin::Source => "Fuente publicada",
        Origin::Proxy => "Fuente de otro lugar o grupo",
    }
}

/// The name of a number: the one of the formula, or the kind of a cost.
pub fn name(scenario: &Scenario, key: &str) -> String {
    if let Some(needed) = scenario.template.inputs().iter().find(|needed| needed.key == key) {
        return needed.label.to_owned();
    }
    let costs = scenario.costs();
    let Some(cost) = costs.iter().find(|cost| *cost.cost_id == *key) else { return key.to_owned() };
    match &cost.tax_code {
        Some(code) => tax(code),
        None => {
            let alike = costs.iter().filter(|other| other.kind == cost.kind);
            numbered(cost.kind, alike.map(|other| &*other.cost_id), key)
        }
    }
}

/// `Producto`, or `Producto 2` when there are several.
pub fn numbered<'a>(kind: CostKind, alike: impl Iterator<Item = &'a str>, id: &str) -> String {
    let alike: Vec<&str> = alike.collect();
    match alike.iter().position(|other| *other == id) {
        Some(at) if alike.len() > 1 => format!("{} {}", kind.label(), at + 1),
        _ => kind.label().to_owned(),
    }
}

/// `iva` is an acronym, `impuesto_al_consumo` is a name.
pub fn tax(code: &str) -> String {
    if code.len() <= 4 {
        return code.to_uppercase();
    }
    let name = code.replace('_', " ");
    let mut letters = name.chars();
    letters.next().map_or(String::new(), |first| first.to_uppercase().chain(letters).collect())
}

/// The name of a tax as a scenario keeps it.
pub fn tax_code(name: &str) -> String {
    let code = slug(name);
    if code.starts_with(|c: char| c.is_ascii_digit()) { format!("impuesto_{code}") } else { code }
}

/// A name in the middle of a sentence: `ocupación`, but `IVA`.
pub fn inside(name: &str) -> String {
    let mut letters = name.chars();
    match (letters.next(), letters.next()) {
        (Some(_), Some(second)) if second.is_uppercase() => name.to_owned(),
        (Some(first), _) => first.to_lowercase().chain(name.chars().skip(1)).collect(),
        _ => String::new(),
    }
}

/// The name of a number with the unit it is typed in.
pub fn measured(scenario: &Scenario, key: &str, unit: Unit) -> String {
    let name = name(scenario, key);
    match unit {
        Unit::SquareMetres => format!("{name}, en{GLUE}m²"),
        Unit::SurfaceRatio => format!("{name}, por{GLUE}m²"),
        Unit::Coverage => format!("{name}, en m² por{GLUE}litro"),
        Unit::Fraction => format!("{name}, en{GLUE}%"),
        Unit::KilosPerNight => format!("{name}, en{GLUE}kg"),
        Unit::Money if currency(scenario) == "COP" => format!("{name}, en pesos"),
        Unit::Money => format!("{name}, en {}", currency(scenario)),
        Unit::Coats | Unit::Rooms | Unit::Days | Unit::Delivered => name,
    }
}

/// How a cost treats its taxes, in one sentence.
pub fn taxes(scenario: &Scenario, cost: &Cost) -> String {
    if cost.kind != CostKind::Tax {
        return cost.tax_basis.label().to_owned();
    }
    let named = |id: &Key| format!("el {}", inside(&name(scenario, id)));
    let bases: Vec<String> = cost.applies_to.iter().map(named).collect();
    format!("Se cobra sobre {}", listed(&bases))
}

/// Reads what a person typed: `1.250,5`, `0,35` or `0.35`. One point followed by exactly three
/// digits groups thousands, as in `1.250`. Nothing typed is an error, never a zero.
pub fn read(typed: &str, unit: Unit) -> Result<Amount, &'static str> {
    if unit != Unit::Fraction && typed.contains('%') {
        return Err("SCENARIO_PERCENT_UNEXPECTED");
    }
    let amount = Amount::new(&plain(typed)?)?;
    match amount.get().over(Exact::HUNDRED) {
        Some(share) if unit == Unit::Fraction => Amount::new(&share.to_string()),
        _ => Ok(amount),
    }
}

/// The same number with digits and one decimal point.
fn plain(typed: &str) -> Result<String, &'static str> {
    let kept = |c: &char| !c.is_whitespace() && !matches!(c, '$' | '%');
    let typed: String = typed.chars().filter(kept).collect();
    match typed.rfind(['.', ',']).filter(|at| ends_whole(&typed, *at)) {
        Some(at) => Ok(format!("{}.{}", ungrouped(&typed[..at])?, &typed[at + 1..])),
        None => ungrouped(&typed),
    }
}

/// Whether the last separator of a number starts its decimals.
fn ends_whole(typed: &str, last: usize) -> bool {
    let (whole, rest) = (&typed[..last], &typed[last + 1..]);
    let comma = typed[last..].starts_with(',');
    if whole.contains(['.', ',']) {
        return !whole.contains(if comma { ',' } else { '.' });
    }
    let thousands = rest.len() == 3 && (1..=3).contains(&whole.len()) && !whole.starts_with('0');
    comma || !thousands
}

/// Without the separators of thousands, which must be all alike and leave groups of three.
fn ungrouped(whole: &str) -> Result<String, &'static str> {
    let Some(at) = whole.find(['.', ',']) else { return Ok(whole.into()) };
    let mark = &whole[at..=at];
    if (1..=3).contains(&at) && whole.split(mark).skip(1).all(|group| group.len() == 3) {
        Ok(whole.replace(mark, ""))
    } else {
        Err("SCENARIO_DECIMAL_INVALID")
    }
}

/// The digits a person sees: a share becomes a percentage.
fn seen(amount: Amount, unit: Unit) -> String {
    let value = amount.get();
    if unit == Unit::Fraction { value.times(Exact::HUNDRED) } else { value }.to_string()
}

/// The number as a field shows it, ready to be read again.
pub fn typed(amount: Amount, unit: Unit) -> String {
    exact(&seen(amount, unit))
}

/// Every digit of a number, grouped.
pub fn exact(digits: &str) -> String {
    let (whole, decimals) = digits.split_once('.').unwrap_or((digits, ""));
    let comma = if decimals.is_empty() { "" } else { "," };
    format!("{}{comma}{decimals}", fmt::group(whole))
}

/// Few enough digits to read at a glance. The page always offers the exact number too.
fn rounded(digits: &str) -> String {
    let Ok(value) = Decimal::from_str(digits) else { return digits.replace('.', ",") };
    let places = match value {
        value if value >= Decimal::ONE_THOUSAND => 0,
        value if value >= Decimal::ONE_HUNDRED => 1,
        value if value >= Decimal::ONE => 2,
        _ => 4,
    };
    fmt::dec(value, places)
}

/// A share that is only read, never used in a sum.
pub fn share(digits: &str) -> String {
    let value = Decimal::from_str(digits).unwrap_or_default();
    fmt::dec(value, if value >= Decimal::ONE { 1 } else { 2 })
}

/// `$ 13.804`, `3,45 USD`.
pub fn money(digits: &str, currency: &str) -> String {
    let pesos = currency == "COP";
    let amount = match Decimal::from_str(digits) {
        Ok(value) if pesos && value >= Decimal::ONE_HUNDRED => fmt::dec(value, 0),
        Ok(value) if value >= Decimal::ONE => fmt::dec(value, 2),
        _ => rounded(digits),
    };
    if pesos { format!("${GLUE}{amount}") } else { format!("{amount} {currency}") }
}

/// A given number with its unit and every digit.
pub fn given(scenario: &Scenario, unit: Unit, amount: Amount) -> String {
    let value = exact(&seen(amount, unit));
    let one = value == "1";
    match unit {
        Unit::SquareMetres => format!("{value} m²"),
        Unit::SurfaceRatio => format!("{value} m² por m²"),
        Unit::Coats => format!("{value} {}", if one { "mano" } else { "manos" }),
        Unit::Coverage => format!("{value} m² por litro y mano"),
        Unit::Fraction => format!("{value} %"),
        Unit::Rooms => format!("{value} {}", if one { "habitación" } else { "habitaciones" }),
        Unit::Days => format!("{value} {}", if one { "día" } else { "días" }),
        Unit::KilosPerNight => format!("{value} kg por noche"),
        Unit::Money if currency(scenario) == "COP" => format!("${GLUE}{value}"),
        Unit::Money => format!("{value} {}", currency(scenario)),
        Unit::Delivered => value,
    }
}

/// `entre 40 y 70 %`, when the number has a least and a greatest value.
pub fn between(scenario: &Scenario, key: &str) -> Option<String> {
    let bounds = scenario.sensitivity.iter().find(|bounds| *bounds.input_key == *key)?;
    let unit = scenario.input(key)?.unit;
    let low = match unit {
        Unit::Money => given(scenario, unit, bounds.low),
        _ => exact(&seen(bounds.low, unit)),
    };
    Some(format!("entre {low} y{GLUE}{}", given(scenario, unit, bounds.high)))
}

pub fn currency(scenario: &Scenario) -> &str {
    scenario.currency.as_deref().unwrap_or("COP")
}

/// What people here pay suppliers in.
const CURRENCIES: [(&str, &str); 6] = [
    ("COP", "Pesos colombianos"),
    ("USD", "Dólares"),
    ("EUR", "Euros"),
    ("CNY", "Yuanes"),
    ("BRL", "Reales de Brasil"),
    ("MXN", "Pesos mexicanos"),
];

/// The currencies to choose from. A scenario saved in another one keeps it.
pub fn currencies(now: &str) -> Vec<Choice> {
    let mut choices: Vec<Choice> =
        CURRENCIES.iter().map(|(code, name)| Choice::new(*code, *name)).collect();
    if !now.is_empty() && CURRENCIES.iter().all(|(code, _)| *code != now) {
        choices.push(Choice::new(now, now));
    }
    choices
}

pub fn currency_name(code: &str) -> &str {
    CURRENCIES.iter().find(|(known, _)| *known == code).map_or(code, |(_, name)| name)
}

/// A result of this scenario with its unit, rounded to read it.
pub fn result(of: &Scenario, digits: &str) -> String {
    match of.template {
        Template::Paint if digits == "1" => "1 litro".into(),
        Template::Paint => format!("{} litros", rounded(digits)),
        Template::Laundry => format!("{} kg", rounded(digits)),
        Template::DeliveredCost => {
            let unit = of.delivered_unit.as_deref().unwrap_or("unidad");
            format!("{} por {unit}", money(digits, currency(of)))
        }
    }
}

/// The same as short as an axis needs it.
pub fn short(of: &Scenario, digits: &str) -> String {
    match of.template {
        Template::DeliveredCost => money(digits, currency(of)),
        _ => result(of, digits),
    }
}

/// What the result counts.
pub const fn meaning(template: Template) -> &'static str {
    match template {
        Template::Paint => "de pintura",
        Template::Laundry => "de ropa por lavar en el periodo",
        Template::DeliveredCost => "es lo que cuesta cada unidad entregada",
    }
}

/// The formula with its numbers in place of the names.
pub fn sum(of: &Evaluation) -> String {
    let scenario = &of.request;
    let value = |key: &str| {
        scenario.input(key).map_or(String::new(), |input| exact(&seen(input.value, input.unit)))
    };
    match scenario.template {
        Template::Paint => format!(
            "{} × {} × {} ÷ {} × (1 + {} %)",
            value("area"),
            value("surface_ratio"),
            value("coats"),
            value("coverage"),
            value("waste"),
        ),
        Template::Laundry => format!(
            "{} × {} × {} % × {}",
            value("rooms"),
            value("operating_days"),
            value("occupancy"),
            value("load"),
        ),
        Template::DeliveredCost => {
            let costs: Vec<String> =
                scenario.costs().iter().map(|cost| exact(&cost.amount.value.to_string())).collect();
            format!("({}) ÷ {}", costs.join(" + "), value("units"))
        }
    }
}
