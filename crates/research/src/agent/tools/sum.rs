//! Sums that Traza makes itself with figures that were already read, so that no figure of an
//! answer is worked out by the model.

use rust_decimal::Decimal;
use schemars::JsonSchema;
use serde::Deserialize;
use traza_cases::folder::ProofKind;
use traza_kit::{At, Error, Result, digest, fmt, text::small};

use super::{Bench, Desk, Input, Output, refused};
use crate::{
    agent::desk::{Found, Record},
    observe::{Draft, Fact, Kind, Locator, Processing},
};

#[derive(Deserialize, JsonSchema, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Operation {
    Suma,
    Promedio,
    Maximo,
    Minimo,
    Conteo,
    Diferencia,
    Division,
    Porcentaje,
    Variacion,
}

impl Operation {
    /// Whether it takes two figures in order, instead of as many as there are.
    const fn pair(self) -> bool {
        matches!(self, Self::Diferencia | Self::Division | Self::Porcentaje | Self::Variacion)
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Sum {
    /// suma, promedio, maximo y minimo usan todas las cifras. conteo cuenta los registros.
    /// diferencia es la primera menos la segunda. division es la primera entre la segunda.
    /// porcentaje dice qué parte de la segunda es la primera. variacion dice cuánto cambió de la
    /// primera a la segunda, en porcentaje.
    operacion: Operation,
    /// Cifras de los registros que ya leíste, cada una como «r3.value_cop»: el nombre del
    /// registro, un punto y el nombre que la cifra tiene entre paréntesis. Para conteo basta con
    /// el nombre del registro.
    valores: Vec<String>,
}

/// A figure of a record.
struct Figure<'a> {
    record: &'a Record,
    fact: &'a Fact,
    value: Decimal,
}

fn record<'a>(desk: &'a Desk, id: &str) -> Result<&'a Record> {
    desk.get(id).ok_or_else(|| refused(format!("No hay ningún registro {id}.")))
}

fn figure<'a>(desk: &'a Desk, written: &str) -> Result<Figure<'a>> {
    let (id, field) = written.trim().split_once('.').ok_or_else(|| {
        refused(format!("«{written}» no dice qué cifra es. Escríbela como «r3.value_cop»."))
    })?;
    let record = record(desk, id)?;
    let known = || {
        let figures = record.facts.iter().filter(|fact| fact.decimal().is_some());
        figures.map(|fact| fact.field.as_str()).collect::<Vec<_>>().join(", ")
    };
    let fact = record.fact(field);
    let figure = fact.and_then(|fact| Some(Figure { record, fact, value: fact.decimal()? }));
    figure.ok_or_else(|| match known() {
        all if all.is_empty() => refused(format!("{id} no tiene cifras.")),
        all => refused(format!("{id} no tiene la cifra «{field}». Tiene: {all}.")),
    })
}

/// Figures of different things are never put together, nor is the same one twice.
fn alike(all: &[Figure], same_field: bool) -> Result<()> {
    let Some(first) = all.first() else { return Err(refused("Falta decir qué cifras.")) };
    let unit = all.iter().all(|one| one.fact.unit == first.fact.unit);
    if !unit {
        return Err(refused("Esas cifras no están en la misma unidad."));
    }
    let same = |one: &Figure| {
        one.fact.field == first.fact.field
            && one.record.kind == first.record.kind
            && one.record.locator.source_id == first.record.locator.source_id
    };
    if same_field && !all.iter().all(same) {
        return Err(refused("Esas cifras no miden lo mismo o no vienen de la misma fuente."));
    }
    let mut ids: Vec<&str> = all.iter().map(|one| one.record.record_id.as_str()).collect();
    ids.sort_unstable();
    let total = ids.len();
    ids.dedup();
    if same_field && ids.len() < total {
        return Err(refused("Hay un registro repetido."));
    }
    Ok(())
}

fn too_large() -> Error {
    refused("El resultado no cabe.")
}

/// The result, its unit and the words that say what it is.
struct Answer {
    value: Decimal,
    unit: String,
    label: String,
}

impl Sum {
    fn count(&self, desk: &Desk) -> Result<(Answer, Vec<String>)> {
        let ids = self.valores.iter().map(|one| one.split('.').next().unwrap_or(one).trim());
        let mut ids: Vec<String> = ids.map(str::to_owned).collect();
        ids.sort_unstable();
        ids.dedup();
        for id in &ids {
            record(desk, id)?;
        }
        if ids.is_empty() {
            return Err(refused("Falta decir qué registros."));
        }
        let value = Decimal::from(ids.len());
        Ok((Answer { value, unit: String::new(), label: "Conteo de registros".into() }, ids))
    }

    fn many(&self, all: &[Figure]) -> Result<Answer> {
        alike(all, true)?;
        let mut total = Decimal::ZERO;
        for one in all {
            total = total.checked_add(one.value).ok_or_else(too_large)?;
        }
        let values = || all.iter().map(|one| one.value);
        let (value, name) = match self.operacion {
            Operation::Promedio => (total / Decimal::from(all.len()), "Promedio"),
            Operation::Maximo => (values().max().unwrap_or_default(), "Mayor valor"),
            Operation::Minimo => (values().min().unwrap_or_default(), "Menor valor"),
            _ => (total, "Suma"),
        };
        let what = small(&all[0].fact.label);
        let of = fmt::count(all.len() as i64, "registro", "registros");
        Ok(Answer {
            value,
            unit: all[0].fact.unit.clone().unwrap_or_default(),
            label: format!("{name} de {what} en {of}"),
        })
    }

    fn two(&self, all: &[Figure]) -> Result<Answer> {
        let [one, other] = all else {
            return Err(refused("Esta operación necesita dos cifras, en orden."));
        };
        if self.operacion != Operation::Division {
            alike(all, false)?;
        }
        let hundred = Decimal::ONE_HUNDRED;
        let over = |up: Decimal, down: Decimal| {
            up.checked_div(down).ok_or_else(|| refused("No se puede dividir entre cero."))
        };
        let unit = one.fact.unit.clone().unwrap_or_default();
        let (value, unit, name) = match self.operacion {
            Operation::Diferencia => (one.value - other.value, unit, "Diferencia"),
            Operation::Division => (over(one.value, other.value)?, String::new(), "División"),
            Operation::Porcentaje => {
                (over(one.value, other.value)? * hundred, "%".into(), "Porcentaje")
            }
            _ => (over(other.value - one.value, one.value)? * hundred, "%".into(), "Cambio"),
        };
        let said = |one: &Figure| format!("{} de {}", small(&one.fact.label), one.record.label);
        let label = match self.operacion {
            Operation::Variacion => format!("{name} de {} a {}", said(one), said(other)),
            Operation::Porcentaje => format!("{name} que es {} de {}", said(one), said(other)),
            _ => format!("{name} entre {} y {}", said(one), said(other)),
        };
        Ok(Answer { value: value.round_dp(4), unit, label })
    }
}

impl Input for Sum {
    const ABOUT: &str = "Hace una cuenta con cifras de registros que ya leíste. Úsala para \
        cualquier total, promedio, diferencia o porcentaje que quieras escribir: nunca hagas la \
        cuenta tú. Solo junta cifras que miden lo mismo, en la misma unidad y de la misma fuente. \
        El resultado es un registro nuevo que se puede citar.";

    fn said(&self) -> String {
        let what = match self.operacion {
            Operation::Suma => "una suma",
            Operation::Promedio => "un promedio",
            Operation::Maximo => "el valor más alto",
            Operation::Minimo => "el valor más bajo",
            Operation::Conteo => "un conteo",
            Operation::Diferencia => "una diferencia",
            Operation::Division => "una división",
            Operation::Porcentaje => "un porcentaje",
            Operation::Variacion => "un cambio entre dos cifras",
        };
        format!("Calculó {what} con {}", fmt::count(self.valores.len() as i64, "cifra", "cifras"))
    }

    async fn read(self, _: &Bench, desk: &Desk) -> Result<Output> {
        let (result, from) = if self.operacion == Operation::Conteo {
            self.count(desk)?
        } else {
            let all: Vec<Figure> =
                self.valores.iter().map(|one| figure(desk, one)).collect::<Result<_>>()?;
            let result = if self.operacion.pair() { self.two(&all)? } else { self.many(&all)? };
            (result, all.iter().map(|one| one.record.record_id.clone()).collect())
        };
        let sample = from.iter().filter_map(|id| desk.get(id)).any(|record| record.is_sample());
        let place = Locator::new("traza-sum", "calculation/1", At::now(), &digest(&self.valores));
        let mut draft = Draft::new(Kind::Sum, &result.label, place)
            .facts([Fact::number("result", "Resultado", Some(result.value), &result.unit)])
            .sample(sample);
        draft.processing = Processing::Calculated;
        draft.derived_from = from;
        Ok(vec![Found::new(ProofKind::Metric, draft)].into())
    }
}
