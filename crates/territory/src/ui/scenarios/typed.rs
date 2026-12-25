//! What a person typed in the form of a scenario, by the name of each control, and how it
//! becomes a scenario and back.

use std::{collections::BTreeMap, fmt::Display};

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Error, List, Result, Str, Text, time::today, unchecked};

use super::words;
use crate::{
    places::Place,
    scenario::{
        AreaBasis, Bounds, Cost, CostKind, Input, Key, Origin, Scenario, Schema, Scope, TaxBasis,
        Template, Unit,
    },
};

/// Where an assumption can be checked, when nobody says more.
const NOWHERE: &str = "Supuesto sin registro";
const MAX_COSTS: usize = 20;

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(transparent)]
pub struct Typed(BTreeMap<String, Vec<String>>);
unchecked!(Typed);

/// A cost of the form.
pub struct CostRow {
    pub id: String,
    pub kind: CostKind,
}

/// What to show the person after a cost is added or taken away.
pub enum Changed {
    Added(String),
    Removed,
}

fn at(name: &str, code: &'static str) -> Error {
    Error::validation(Some(name.into()), code)
}

fn unknown() -> Error {
    Error::missing("SCENARIO_KIND_UNKNOWN", "Ese cálculo no existe. Elige uno de la lista.")
}

impl Typed {
    pub fn get(&self, name: &str) -> &str {
        self.all(name).first().map_or("", String::as_str)
    }

    pub fn all(&self, name: &str) -> &[String] {
        self.0.get(name).map(Vec::as_slice).unwrap_or_default()
    }

    /// Replaces a value. An empty one leaves the control blank.
    pub fn set(&mut self, name: &str, value: impl Display) {
        self.0.insert(name.into(), vec![value.to_string()]);
    }

    fn add(&mut self, name: &str, value: String) {
        self.0.entry(name.into()).or_default().push(value);
    }

    /// A form nobody has filled. Only what is already known has a value.
    pub fn blank(template: Template, place: Option<&Place>) -> Self {
        let mut typed = Self::default();
        typed.set("calculo", template);
        typed.set("corte", today());
        if let Some(place) = place {
            typed.set("lugar", place.full());
        }
        if template == Template::DeliveredCost {
            typed.set("moneda", "COP");
            typed.add_cost(CostKind::Product);
            typed.add_cost(CostKind::Freight);
        }
        typed
    }

    pub fn template(&self) -> Result<Template> {
        Template::parse(self.get("calculo")).ok_or_else(unknown)
    }

    pub fn costs(&self) -> Result<Vec<CostRow>> {
        let row = |text: &String| {
            let (id, kind) = text.split_once(':')?;
            Some(CostRow { id: Key::new(id).ok()?.to_string(), kind: CostKind::parse(kind)? })
        };
        let rows: Option<Vec<CostRow>> = self.all("costo").iter().map(row).collect();
        rows.ok_or_else(|| at("costo", "PARAMETERS_INVALID"))
    }

    fn add_cost(&mut self, kind: CostKind) -> String {
        let taken = |id: &str| self.all("costo").iter().any(|line| line.starts_with(id));
        let id = (1..).map(|number| format!("{kind}_{number}"));
        let id = id.into_iter().find(|id| !taken(&format!("{id}:"))).unwrap_or_default();
        self.add("costo", format!("{id}:{kind}"));
        id
    }

    /// `agregar:tax` or `quitar:freight_2`. Everything else that was typed stays.
    pub fn change(&mut self, order: &str) -> Result<Changed> {
        let invalid = || at("cambio", "PARAMETERS_INVALID");
        let (verb, what) = order.split_once(':').ok_or_else(invalid)?;
        if verb == "agregar" {
            let kind = CostKind::parse(what).ok_or_else(invalid)?;
            if self.all("costo").len() >= MAX_COSTS {
                return Err(at("costo", "SCENARIO_TOO_MANY_COSTS"));
            }
            return Ok(Changed::Added(self.add_cost(kind)));
        }
        for (name, values) in &mut self.0 {
            if name == "costo" || name.ends_with("_sobre") {
                values.retain(|cost| cost.split(':').next() != Some(what));
            }
        }
        // `product_valor` belongs to `product`, `product_1_valor` does not.
        let own = format!("{what}_");
        let its = |name: &str| name.strip_prefix(&own).is_some_and(|part| !part.contains('_'));
        self.0.retain(|name, _| !its(name));
        Ok(Changed::Removed)
    }

    /// The scenario as the form writes it. [`Self::read`] gives back the same one.
    pub fn fill(scenario: &Scenario) -> Self {
        let mut typed = Self::default();
        let scope = &scenario.scope;
        typed.set("calculo", scenario.template);
        typed.set("titulo", &scenario.title);
        typed.set("pregunta", &scope.question);
        typed.set("lugar", &scope.geography);
        typed.set("grupo", &scope.universe);
        typed.set("desde", scope.period_start);
        typed.set("hasta", scope.period_end);
        typed.set("corte", scope.as_of);
        typed.set("medida", scenario.area_basis.map_or("", AreaBasis::as_str));
        typed.set("cuenta", scenario.area_eligibility.as_deref().unwrap_or_default());
        typed.set("moneda", scenario.currency.as_deref().unwrap_or_default());
        typed.set("unidad", scenario.delivered_unit.as_deref().unwrap_or_default());
        typed.set("entrega", scenario.delivery_basis.as_deref().unwrap_or_default());
        for (key, _, input) in scenario.all_inputs() {
            typed.fill_input(key, input, scope);
        }
        for bounds in &scenario.sensitivity {
            let Some(input) = scenario.input(&bounds.input_key) else { continue };
            let key = &*bounds.input_key;
            typed.set(&format!("{key}_minimo"), words::typed(bounds.low, input.unit));
            typed.set(&format!("{key}_maximo"), words::typed(bounds.high, input.unit));
        }
        for cost in scenario.costs() {
            let id = &*cost.cost_id;
            typed.add("costo", format!("{id}:{}", cost.kind));
            typed.set(&format!("{id}_impuestos"), cost.tax_basis);
            typed.set(
                &format!("{id}_nombre"),
                cost.tax_code.as_deref().map_or_else(String::new, words::tax),
            );
            for base in &cost.applies_to {
                typed.add(&format!("{id}_sobre"), base.to_string());
            }
        }
        typed
    }

    fn fill_input(&mut self, key: &str, input: &Input, scope: &Scope) {
        let mut set = |part: &str, value: &dyn Display| self.set(&format!("{key}_{part}"), value);
        set("valor", &words::typed(input.value, input.unit));
        set("origen", &input.origin);
        set("motivo", &input.explanation);
        let (from, until) = whole(scope);
        let usual = input.valid_from == from && input.valid_until == until;
        if input.locator != NOWHERE {
            set("revisar", &input.locator);
        }
        if input.origin == Origin::Assumption && !(usual && input.locator == NOWHERE) {
            set("detalle", &1);
        }
        if let (Some(id), Some(revision)) = (&input.source_id, &input.source_revision) {
            set("fuente", id);
            set("version", revision);
        }
        if !usual {
            set("desde", &input.valid_from);
            set("hasta", &input.valid_until);
        }
        if *input.geography != *scope.geography {
            set("lugar", &input.geography);
        }
        if input.universe != scope.universe {
            set("grupo", &input.universe);
        }
    }

    fn text<const MIN: usize, const MAX: usize>(&self, name: &str) -> Result<Str<MIN, MAX>> {
        let value = self.get(name).replace("\r\n", "\n");
        if value.trim().is_empty() {
            return Err(at(name, "FIELD_REQUIRED"));
        }
        Str::new(value).map_err(|code| at(name, code))
    }

    fn day(&self, name: &str) -> Result<Option<NaiveDate>> {
        match self.get(name) {
            "" => Ok(None),
            day => day.parse().map(Some).map_err(|_| at(name, "DATE_INVALID")),
        }
    }

    fn needed_day(&self, name: &str) -> Result<NaiveDate> {
        self.day(name)?.ok_or_else(|| at(name, "FIELD_REQUIRED"))
    }

    fn choice<T>(&self, name: &str, parse: fn(&str) -> Option<T>) -> Result<T> {
        parse(self.get(name)).ok_or_else(|| at(name, "FIELD_REQUIRED"))
    }

    /// Builds the scenario. The first thing missing or wrong is named with its control.
    pub fn read(&self) -> Result<Scenario> {
        let template = self.template()?;
        let title = self.text("titulo")?;
        let scope = Scope {
            question: self.text("pregunta")?,
            geography: self.text("lugar")?,
            universe: self.text("grupo")?,
            period_start: self.needed_day("desde")?,
            period_end: self.needed_day("hasta")?,
            as_of: self.needed_day("corte")?,
        };
        let mut inputs = BTreeMap::new();
        for needed in template.inputs() {
            let key = Key::new(needed.key).map_err(Error::internal)?;
            inputs.insert(key, self.input(needed.key, needed.unit, &scope)?);
        }
        let mut scenario = Scenario {
            schema_version: Schema::First,
            template,
            title,
            scope,
            inputs,
            sensitivity: List::default(),
            area_basis: None,
            area_eligibility: None,
            currency: None,
            delivered_unit: None,
            delivery_basis: None,
            costs: None,
        };
        match template {
            Template::Paint => {
                scenario.area_basis = Some(self.choice("medida", AreaBasis::parse)?);
                scenario.area_eligibility = Some(self.text("cuenta")?);
            }
            Template::DeliveredCost => self.read_costs(&mut scenario)?,
            Template::Laundry => {}
        }
        scenario.sensitivity = self.ranges(&scenario)?;
        Ok(scenario)
    }

    fn input(&self, key: &str, unit: Unit, scope: &Scope) -> Result<Input> {
        let name = |part: &str| format!("{key}_{part}");
        let origin = self.choice(&name("origen"), Origin::parse)?;
        let cited = matches!(origin, Origin::Source | Origin::Proxy);
        let given =
            |part: &str| (!self.get(&name(part)).is_empty()).then(|| self.text(&name(part)));
        // What was typed in a part of the form that is out of sight says nothing about it.
        let details = origin != Origin::Assumption || !self.get(&name("detalle")).is_empty();
        let day = |part: &str| if details { self.day(&name(part)) } else { Ok(None) };
        let elsewhere = |part: &str| given(part).filter(|_| origin == Origin::Proxy).transpose();
        let (geography, universe): (Option<Text>, Option<Text>) =
            (elsewhere("lugar")?, elsewhere("grupo")?);
        if origin == Origin::Proxy && geography.is_none() && universe.is_none() {
            return Err(at(&name("lugar"), "SCENARIO_PROXY_SCOPE_REQUIRED"));
        }
        let value = words::read(self.get(&name("valor")), unit);
        let whole = whole(scope);
        Ok(Input {
            value: value.map_err(|code| at(&name("valor"), code))?,
            unit,
            origin,
            explanation: self.text(&name("motivo"))?,
            locator: match given("revisar").filter(|_| details) {
                Some(place) => place?,
                None if origin == Origin::Assumption => Text::clip(NOWHERE),
                None => return Err(at(&name("revisar"), "FIELD_REQUIRED")),
            },
            source_id: cited.then(|| self.text(&name("fuente"))).transpose()?,
            source_revision: cited.then(|| self.text(&name("version"))).transpose()?,
            valid_from: day("desde")?.unwrap_or(whole.0),
            valid_until: day("hasta")?.unwrap_or(whole.1),
            geography: geography.unwrap_or_else(|| Text::clip(&scope.geography)),
            universe: universe.unwrap_or_else(|| scope.universe.clone()),
        })
    }

    fn read_costs(&self, scenario: &mut Scenario) -> Result<()> {
        let currency = Str::new(self.get("moneda").trim().to_uppercase());
        let currency: Str<1, 3> =
            currency.map_err(|_| at("moneda", "SCENARIO_CURRENCY_INVALID"))?;
        let delivery: Text = self.text("entrega")?;
        let mut costs = Vec::new();
        for CostRow { id, kind } in self.costs()? {
            let name = |part: &str| format!("{id}_{part}");
            let key = |id: &str| Key::new(id).map_err(|code| at(&name("nombre"), code));
            let tax = kind == CostKind::Tax;
            let (mut tax_code, mut applies_to) = (None, List::default());
            if tax {
                let called: Str<1, 60> = self.text(&name("nombre"))?;
                tax_code = Some(key(&words::tax_code(&called))?);
                let bases = self.all(&name("sobre")).iter().map(|id| key(id));
                applies_to = List::new(bases.collect::<Result<Vec<_>>>()?)
                    .map_err(|code| at(&name("sobre"), code))?;
            }
            costs.push(Cost {
                amount: self.input(&id, Unit::Money, &scenario.scope)?,
                tax_basis: if tax {
                    TaxBasis::NotApplicable
                } else {
                    self.choice(&name("impuestos"), TaxBasis::parse)?
                },
                cost_id: key(&id)?,
                kind,
                currency: currency.clone(),
                delivery_basis: delivery.clone(),
                tax_code,
                applies_to,
            });
        }
        scenario.costs =
            Some(List::new(costs).map_err(|_| at("costo", "SCENARIO_TOO_MANY_COSTS"))?);
        scenario.currency = Some(currency);
        scenario.delivered_unit = Some(self.text("unidad")?);
        scenario.delivery_basis = Some(delivery);
        Ok(())
    }

    /// The least and the most of each number. When only one is given, the number itself is the
    /// other end.
    fn ranges(&self, scenario: &Scenario) -> Result<List<Bounds, 10>> {
        let mut ranges = Vec::new();
        for key in scenario.keys() {
            let Some(input) = scenario.input(key) else { continue };
            let end = |part: &str| {
                let name = format!("{key}_{part}");
                let typed = Some(self.get(&name)).filter(|typed| !typed.is_empty());
                typed
                    .map(|typed| words::read(typed, input.unit).map_err(|code| at(&name, code)))
                    .transpose()
            };
            let (low, high) = (end("minimo")?, end("maximo")?);
            if low.is_none() && high.is_none() {
                continue;
            }
            ranges.push(Bounds {
                input_key: Key::new(key).map_err(Error::internal)?,
                low: low.unwrap_or(input.value),
                high: high.unwrap_or(input.value),
            });
        }
        let last = ranges.get(10).map(|range| format!("{}_minimo", &*range.input_key));
        List::new(ranges).map_err(|_| at(&last.unwrap_or_default(), "SCENARIO_TOO_MANY_RANGES"))
    }
}

/// The days a number is good for unless the person says otherwise.
fn whole(scope: &Scope) -> (NaiveDate, NaiveDate) {
    (scope.period_start.min(scope.as_of), scope.period_end.max(scope.as_of))
}

/// Names the control of the form where a problem of the scenario is solved.
pub fn located(problem: Error, scenario: &Scenario) -> Error {
    match problem.field().and_then(|field| control(field, scenario)) {
        Some(name) => problem.on(name),
        None => problem,
    }
}

fn control(field: &str, scenario: &Scenario) -> Option<String> {
    let known = match field {
        "title" => "titulo",
        "scope.question" => "pregunta",
        "scope.geography" => "lugar",
        "scope.universe" => "grupo",
        "scope.period_start" => "desde",
        "scope.period_end" => "hasta",
        "scope.as_of" => "corte",
        "area_basis" => "medida",
        "area_eligibility" => "cuenta",
        "currency" => "moneda",
        "delivered_unit" => "unidad",
        "delivery_basis" => "entrega",
        _ => "",
    };
    if !known.is_empty() {
        return Some(known.into());
    }
    let (owner, part) = field.rsplit_once('.')?;
    let part = match part {
        "value" | "unit" => "valor",
        "origin" => "origen",
        "explanation" => "motivo",
        "locator" => "revisar",
        "source_id" => "fuente",
        "source_revision" => "version",
        "valid_from" => "desde",
        "valid_until" => "hasta",
        "geography" => "lugar",
        "universe" => "grupo",
        "low" => "minimo",
        "high" => "maximo",
        "tax_basis" => "impuestos",
        "tax_code" => "nombre",
        "applies_to" => "sobre",
        _ => return None,
    };
    let owner = owner.strip_suffix(".amount").unwrap_or(owner);
    let index = |list: &str| -> Option<usize> {
        owner.strip_prefix(list)?.strip_prefix('[')?.strip_suffix(']')?.parse().ok()
    };
    let key: &str = match owner.strip_prefix("inputs.") {
        Some(key) => key,
        None => match index("costs") {
            Some(at) => &scenario.costs().get(at)?.cost_id,
            None => &scenario.sensitivity.get(index("sensitivity")?)?.input_key,
        },
    };
    Some(format!("{key}_{part}"))
}
