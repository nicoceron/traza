//! What a person gives to calculate a scenario: a formula, what it is about, and every number
//! with where it comes from.

use std::collections::{BTreeMap, BTreeSet};

use chrono::NaiveDate;
use serde::{Deserialize, Deserializer, Serialize, de::Error as _};
use traza_kit::{Check, List, Rule, Str, Text, choice, rule};

use super::exact::Amount;

choice! {
    pub enum Template {
        Paint = "paint" => "Cuánta pintura se necesita",
        Laundry = "laundry" => "Cuánta ropa se lava",
        DeliveredCost = "delivered_cost" => "Cuánto cuesta cada unidad entregada",
    }
}

choice! {
    #[derive(Default)]
    pub enum Schema {
        #[default]
        First = "scenario-input/1" => "Escenario",
    }
}

choice! {
    /// What a number measures. Two numbers are never combined unless the formula expects both.
    pub enum Unit {
        SquareMetres = "m2" => "m²",
        SurfaceRatio = "surface_ratio" => "m² pintables por m² de área",
        Coats = "coats" => "manos",
        Coverage = "m2_per_litre" => "m² por litro y mano",
        Fraction = "fraction" => "fracción de 0 a 1",
        Rooms = "rooms" => "habitaciones",
        Days = "days" => "días",
        KilosPerNight = "kg_per_occupied_room_night" => "kg por habitación ocupada y noche",
        Money = "money" => "importe total en la moneda indicada",
        Delivered = "delivered_units" => "unidades entregadas",
    }
}

choice! {
    /// Where a number comes from.
    pub enum Origin {
        Record = "customer_record" => "Un registro mío",
        Assumption = "assumption" => "Un supuesto mío",
        Source = "source_reference" => "Una fuente publicada",
        Proxy = "proxy" => "Una fuente de otro lugar o grupo",
    }
}

choice! {
    pub enum AreaBasis {
        Measured = "measured_existing_surface" => "Superficie que ya existe y se midió",
        Specified = "specified_construction_scope" => "Superficie de una obra por construir",
    }
}

choice! {
    pub enum CostKind {
        Product = "product" => "Producto",
        Freight = "freight" => "Flete",
        Handling = "handling" => "Manejo",
        Tax = "tax" => "Impuesto",
    }
}

choice! {
    /// Whether a cost already carries its taxes.
    pub enum TaxBasis {
        Excluded = "excluded" => "Sin impuestos",
        Included = "included" => "Con impuestos incluidos",
        NotApplicable = "not_applicable" => "No lleva impuestos",
    }
}

/// Name of an input or of a cost: lowercase letters, digits and `_`.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize)]
#[serde(transparent)]
pub struct Key(String);

impl Key {
    pub fn new(text: &str) -> Result<Self, &'static str> {
        let text = text.trim();
        let valid = text.len() <= 60
            && text.starts_with(|c: char| c.is_ascii_lowercase())
            && text.bytes().all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_'));
        if valid { Ok(Self(text.to_owned())) } else { Err("SCENARIO_KEY_INVALID") }
    }
}

impl std::ops::Deref for Key {
    type Target = str;
    fn deref(&self) -> &str {
        &self.0
    }
}

impl std::borrow::Borrow<str> for Key {
    fn borrow(&self) -> &str {
        &self.0
    }
}

impl<'de> Deserialize<'de> for Key {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::new(&String::deserialize(deserializer)?).map_err(D::Error::custom)
    }
}

/// What the scenario is about. Two scenarios are comparable only when all of this matches.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    pub question: Text,
    pub geography: Str<1, 300>,
    /// Who or what is counted.
    pub universe: Text,
    pub period_start: NaiveDate,
    pub period_end: NaiveDate,
    pub as_of: NaiveDate,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Input {
    pub value: Amount,
    pub unit: Unit,
    pub origin: Origin,
    pub explanation: Text,
    /// Where the number can be checked.
    pub locator: Text,
    #[serde(default)]
    pub source_id: Option<Text>,
    #[serde(default)]
    pub source_revision: Option<Text>,
    pub valid_from: NaiveDate,
    pub valid_until: NaiveDate,
    pub geography: Text,
    pub universe: Text,
}

/// The least and the most an input could be, to see how much the result moves.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Bounds {
    pub input_key: Key,
    pub low: Amount,
    pub high: Amount,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cost {
    pub cost_id: Key,
    pub kind: CostKind,
    pub amount: Input,
    pub currency: Str<1, 3>,
    pub delivery_basis: Text,
    pub tax_basis: TaxBasis,
    #[serde(default)]
    pub tax_code: Option<Key>,
    /// Costs this tax was charged on.
    #[serde(default)]
    pub applies_to: List<Key, 20>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Scenario {
    #[serde(default)]
    pub schema_version: Schema,
    pub template: Template,
    pub title: Str<3, 200>,
    pub scope: Scope,
    pub inputs: BTreeMap<Key, Input>,
    #[serde(default)]
    pub sensitivity: List<Bounds, 10>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub area_basis: Option<AreaBasis>,
    /// Which part of the area counts and why.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub area_eligibility: Option<Text>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub currency: Option<Str<1, 3>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub delivered_unit: Option<Str<1, 80>>,
    /// Where and how the goods are handed over.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub delivery_basis: Option<Text>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub costs: Option<List<Cost, 20>>,
}

/// An input a formula needs.
#[derive(Debug)]
pub struct Needed {
    pub key: &'static str,
    pub label: &'static str,
    pub unit: Unit,
    /// A zero here would make the question meaningless.
    pub positive: bool,
}

const fn needed(key: &'static str, label: &'static str, unit: Unit, positive: bool) -> Needed {
    Needed { key, label, unit, positive }
}

const PAINT: [Needed; 5] = [
    needed("area", "Área", Unit::SquareMetres, true),
    needed("surface_ratio", "Superficie pintable", Unit::SurfaceRatio, true),
    needed("coats", "Manos de pintura", Unit::Coats, true),
    needed("coverage", "Rendimiento de la pintura", Unit::Coverage, true),
    needed("waste", "Desperdicio", Unit::Fraction, false),
];
const LAUNDRY: [Needed; 4] = [
    needed("rooms", "Habitaciones", Unit::Rooms, true),
    needed("operating_days", "Días de operación", Unit::Days, true),
    needed("occupancy", "Ocupación", Unit::Fraction, false),
    needed("load", "Ropa por habitación", Unit::KilosPerNight, true),
];
const DELIVERED_COST: [Needed; 1] = [needed("units", "Unidades entregadas", Unit::Delivered, true)];

impl Template {
    pub fn inputs(self) -> &'static [Needed] {
        match self {
            Self::Paint => &PAINT,
            Self::Laundry => &LAUNDRY,
            Self::DeliveredCost => &DELIVERED_COST,
        }
    }

    /// The formula for a person.
    pub fn formula(self) -> &'static str {
        match self {
            Self::Paint => {
                "Área × superficie pintable × manos ÷ rendimiento de la pintura × (1 + desperdicio)"
            }
            Self::Laundry => "Habitaciones × días de operación × ocupación × ropa por habitación",
            Self::DeliveredCost => {
                "(Producto + flete + manejo + impuestos que no estaban incluidos) ÷ unidades \
                 entregadas"
            }
        }
    }
}

impl Input {
    fn check_at(&self, at: &str) -> Result<(), Rule> {
        let on = |code, field: &str| Rule::on(code, format!("{at}.{field}"));
        if self.valid_from > self.valid_until {
            return Err(on("SCENARIO_INPUT_VALIDITY_ORDER", "valid_until"));
        }
        let cited = matches!(self.origin, Origin::Source | Origin::Proxy);
        if cited && self.source_id.is_none() {
            return Err(on("SCENARIO_SOURCE_REVISION_REQUIRED", "source_id"));
        }
        if cited && self.source_revision.is_none() {
            return Err(on("SCENARIO_SOURCE_REVISION_REQUIRED", "source_revision"));
        }
        if !cited && (self.source_id.is_some() || self.source_revision.is_some()) {
            return Err(on("SCENARIO_SOURCE_REQUIRES_REFERENCE_OR_PROXY_ORIGIN", "origin"));
        }
        let value = self.value.get();
        if self.unit == Unit::Fraction && value > super::Exact::ONE {
            return Err(on("SCENARIO_FRACTION_OUT_OF_RANGE", "value"));
        }
        if matches!(self.unit, Unit::Coats | Unit::Rooms | Unit::Days) && !value.is_whole() {
            return Err(on("SCENARIO_INTEGER_UNIT_REQUIRED", "value"));
        }
        Ok(())
    }
}

impl Cost {
    fn check_at(&self, at: &str) -> Result<(), Rule> {
        let on = |code, field: &str| Rule::on(code, format!("{at}.{field}"));
        if self.amount.unit != Unit::Money {
            return Err(on("SCENARIO_COST_REQUIRES_MONEY", "amount.unit"));
        }
        if self.kind == CostKind::Tax {
            if self.tax_code.is_none() {
                return Err(on("SCENARIO_EXPLICIT_TAX_SCOPE_REQUIRED", "tax_code"));
            }
            if self.applies_to.is_empty() {
                return Err(on("SCENARIO_EXPLICIT_TAX_SCOPE_REQUIRED", "applies_to"));
            }
            if self.tax_basis != TaxBasis::NotApplicable {
                return Err(on("SCENARIO_EXPLICIT_TAX_SCOPE_REQUIRED", "tax_basis"));
            }
            let distinct: BTreeSet<_> = self.applies_to.iter().collect();
            if distinct.len() != self.applies_to.len() {
                return Err(on("SCENARIO_DUPLICATE_TAX_SCOPE", "applies_to"));
            }
        } else if self.tax_code.is_some() || !self.applies_to.is_empty() {
            return Err(on("SCENARIO_TAX_SCOPE_ONLY_ON_TAX", "applies_to"));
        }
        Ok(())
    }
}

impl Check for Scenario {
    fn check(&self) -> Result<(), Rule> {
        let scope = &self.scope;
        rule!(scope.period_start <= scope.period_end, "SCENARIO_PERIOD_ORDER", "scope.period_end");
        for (_, at, input) in self.all_inputs() {
            input.check_at(&at)?;
        }
        for (index, bounds) in self.sensitivity.iter().enumerate() {
            let field = format!("sensitivity[{index}].high");
            rule!(bounds.low < bounds.high, "SCENARIO_SENSITIVITY_ORDER", field);
        }
        for (index, cost) in self.costs().iter().enumerate() {
            cost.check_at(&format!("costs[{index}]"))?;
        }
        self.check_fields()?;
        self.check_costs()?;
        self.check_inputs()?;
        self.check_sensitivity()?;
        self.check_taxes()
    }
}

impl Scenario {
    pub fn costs(&self) -> &[Cost] {
        self.costs.as_deref().unwrap_or_default()
    }

    /// Every number in the order of the formula, so that the first one that is wrong is also the
    /// first one a person sees: its key, where it is in the request, and the number.
    pub fn all_inputs(&self) -> impl Iterator<Item = (&str, String, &Input)> {
        let order = |key: &str| self.template.inputs().iter().position(|need| need.key == key);
        let mut inputs: Vec<(&str, String, &Input)> = self
            .inputs
            .iter()
            .map(|(key, input)| (&**key, format!("inputs.{}", &**key), input))
            .collect();
        inputs.sort_by_key(|(key, ..)| order(key).unwrap_or(usize::MAX));
        let costs = self.costs().iter().enumerate();
        inputs.into_iter().chain(costs.map(|(index, cost)| {
            let key: &str = &cost.cost_id;
            (key, format!("costs[{index}].amount"), &cost.amount)
        }))
    }

    /// Keys in the order of the formula, which is the one people expect to read.
    pub fn keys(&self) -> impl Iterator<Item = &str> {
        let formula = self.template.inputs().iter().map(|needed| needed.key);
        formula.chain(self.costs().iter().map(|cost| &*cost.cost_id))
    }

    pub fn input(&self, key: &str) -> Option<&Input> {
        self.all_inputs().find(|(known, ..)| *known == key).map(|(.., input)| input)
    }

    /// Replaces the value of one input.
    pub(super) fn set(&mut self, key: &str, value: Amount) {
        if let Some(input) = self.inputs.get_mut(key) {
            input.value = value;
        }
        let costs = self.costs.iter_mut().flat_map(|costs| costs.as_mut_slice());
        costs.filter(|cost| *cost.cost_id == *key).for_each(|cost| cost.amount.value = value);
    }

    /// Each formula asks for its own details and refuses those of another one.
    fn check_fields(&self) -> Result<(), Rule> {
        let paint = self.template == Template::Paint;
        let delivered = self.template == Template::DeliveredCost;
        let fields = [
            ("area_basis", paint, self.area_basis.is_some()),
            ("area_eligibility", paint, self.area_eligibility.is_some()),
            ("currency", delivered, self.currency.is_some()),
            ("delivered_unit", delivered, self.delivered_unit.is_some()),
            ("delivery_basis", delivered, self.delivery_basis.is_some()),
            ("costs", delivered, self.costs.is_some()),
        ];
        for (field, expected, given) in fields {
            rule!(!expected || given, "FIELD_REQUIRED", field);
            rule!(expected || !given, "PARAMETERS_INVALID", field);
        }
        let letters = |text: &str| text.len() == 3 && text.bytes().all(|b| b.is_ascii_uppercase());
        rule!(
            self.currency.as_deref().is_none_or(letters),
            "SCENARIO_CURRENCY_INVALID",
            "currency"
        );
        Ok(())
    }

    fn check_inputs(&self) -> Result<(), Rule> {
        let expected: BTreeSet<&str> = self.template.inputs().iter().map(|need| need.key).collect();
        let given: BTreeSet<&str> = self.inputs.keys().map(|key| &**key).collect();
        rule!(expected == given, "SCENARIO_REQUIRED_INPUTS_MISMATCH", "inputs");
        for need in self.template.inputs() {
            let Some(input) = self.inputs.get(need.key) else { continue };
            let field = |name: &str| format!("inputs.{}.{name}", need.key);
            rule!(input.unit == need.unit, "SCENARIO_UNIT_MISMATCH", field("unit"));
            rule!(
                !need.positive || !input.value.get().is_zero(),
                "SCENARIO_POSITIVE_INPUT_REQUIRED",
                field("value")
            );
        }
        let scope = &self.scope;
        for (_, at, input) in self.all_inputs() {
            let current = (input.valid_from..=input.valid_until).contains(&scope.as_of);
            rule!(current, "SCENARIO_INPUT_OUTSIDE_VALIDITY", format!("{at}.valid_until"));
            if input.origin != Origin::Proxy {
                let code = "SCENARIO_SCOPE_MISMATCH_USE_EXPLICIT_PROXY";
                rule!(*input.geography == *scope.geography, code, format!("{at}.geography"));
                rule!(input.universe == scope.universe, code, format!("{at}.universe"));
            }
        }
        if let Some(days) = self.inputs.get("operating_days") {
            let period = (scope.period_end - scope.period_start).num_days() + 1;
            let fits = Amount::new(&period.to_string()).is_ok_and(|period| days.value <= period);
            rule!(fits, "SCENARIO_OPERATING_DAYS_EXCEED_PERIOD", "inputs.operating_days.value");
        }
        Ok(())
    }

    fn check_sensitivity(&self) -> Result<(), Rule> {
        let mut seen = BTreeSet::new();
        for (index, bounds) in self.sensitivity.iter().enumerate() {
            let field = |name: &str| format!("sensitivity[{index}].{name}");
            let fresh = seen.insert(&*bounds.input_key);
            rule!(fresh, "SCENARIO_DUPLICATE_SENSITIVITY", field("input_key"));
            let Some(input) = self.input(&bounds.input_key) else {
                return Err(Rule::on("SCENARIO_SENSITIVITY_INPUT_UNKNOWN", field("input_key")));
            };
            let code = "SCENARIO_SENSITIVITY_MUST_CONTAIN_BASELINE";
            rule!(bounds.low <= input.value, code, field("low"));
            rule!(input.value <= bounds.high, code, field("high"));
        }
        Ok(())
    }

    fn check_costs(&self) -> Result<(), Rule> {
        if self.template != Template::DeliveredCost {
            return Ok(());
        }
        let mut seen: BTreeSet<&str> = self.inputs.keys().map(|key| &**key).collect();
        for (index, cost) in self.costs().iter().enumerate() {
            let fresh = seen.insert(&cost.cost_id);
            rule!(fresh, "SCENARIO_DUPLICATE_COST", format!("costs[{index}].cost_id"));
        }
        for kind in [CostKind::Product, CostKind::Freight] {
            let given = self.costs().iter().any(|cost| cost.kind == kind);
            rule!(given, "SCENARIO_PRODUCT_AND_FREIGHT_REQUIRED", "costs");
        }
        for (index, cost) in self.costs().iter().enumerate() {
            let code = "SCENARIO_COST_CURRENCY_OR_DELIVERY_MISMATCH";
            let field = |name: &str| format!("costs[{index}].{name}");
            rule!(Some(&cost.currency) == self.currency.as_ref(), code, field("currency"));
            let place = Some(&cost.delivery_basis) == self.delivery_basis.as_ref();
            rule!(place, code, field("delivery_basis"));
        }
        Ok(())
    }

    /// A tax counts once over each cost, and only over costs that did not include it.
    fn check_taxes(&self) -> Result<(), Rule> {
        let mut taxed: BTreeSet<(&str, &str)> = BTreeSet::new();
        for (index, tax) in self.costs().iter().enumerate() {
            for target in &tax.applies_to {
                let base = self.costs().iter().find(|cost| cost.cost_id == *target);
                let eligible = base.is_some_and(|cost| {
                    cost.kind != CostKind::Tax && cost.tax_basis == TaxBasis::Excluded
                });
                let fresh = taxed.insert((tax.tax_code.as_deref().unwrap_or_default(), target));
                rule!(
                    eligible && fresh,
                    "SCENARIO_TAX_DOUBLE_COUNT_OR_INVALID_BASIS",
                    format!("costs[{index}].applies_to")
                );
            }
        }
        for (index, cost) in self.costs().iter().enumerate() {
            let covered = taxed.iter().any(|(_, target)| **target == *cost.cost_id);
            rule!(
                cost.tax_basis != TaxBasis::Excluded || covered,
                "SCENARIO_EXCLUDED_TAX_COMPONENT_REQUIRED",
                format!("costs[{index}].tax_basis")
            );
        }
        Ok(())
    }
}
