//! Totals that an official table publishes for a department and a year, beside the year before.

use std::{cmp::Reverse, collections::HashMap};

use rust_decimal::Decimal;
use serde_json::json;
use traza_kit::{At, Result, sha256};
use traza_net::Lake;
use traza_territory::{
    places,
    recipes::{self, Answer, Delivery, Recipe, Row},
};
use traza_web::App;

use super::{Claim, unknown};
use crate::{
    capability::Want,
    observe::{Draft, Fact, Geography, Kind, Locator},
    run::turn::Outcome,
};

/// Figures a group may carry besides the one that tells its size.
const EXTRA: [(&str, &str, &str); 3] = [
    ("value_cop", "Valor firmado", "COP"),
    ("harvested_hectares", "Área cosechada", "hectáreas"),
    ("yield_t_ha", "Rendimiento", "toneladas por hectárea"),
];

pub async fn read(app: &App, claim: &Claim) -> Result<Outcome> {
    let (id, department, year) =
        (claim.text("recipe_id")?, claim.text("department")?, claim.year()?);
    let recipe = recipes::recipe(id).ok_or_else(|| unknown("sector"))?;
    let want = Want::of_recipe(id).ok_or_else(|| unknown("sector"))?;
    let answer = recipes::read(app, id, department, year).await?;
    let place = places::get(department).ok_or_else(|| unknown("department"))?;
    let read = Read {
        recipe,
        answer: &answer,
        place: Geography::department(place, "Departamento que publica la fuente"),
        year,
        sample: app.get::<Lake>().local(recipe.dataset)?.is_some_and(|table| table.manifest.sample),
    };
    let mut groups: Vec<&Row> = answer.record.rows.iter().filter(|r| r.year == year).collect();
    groups.sort_by_cached_key(|row| (Reverse(read.size(row)), read.key(row)));
    let before: HashMap<String, &Row> = answer
        .record
        .rows
        .iter()
        .filter(|row| row.year == year - 1)
        .map(|row| (read.key(row), row))
        .collect();
    let kept = groups.len().min(claim.room());
    let first = read.whole(want, groups.len(), kept)?;
    let rest = groups[..kept].iter().map(|row| read.group(row, before.get(&read.key(row))));
    let drafts = std::iter::once(Ok(first)).chain(rest).collect::<Result<Vec<Draft>>>()?;
    let gap = if answer.cache_status == Delivery::Stale {
        Some("SOURCE_STALE")
    } else if groups.is_empty() {
        Some("NO_GROUPS_IN_PERIOD")
    } else {
        (groups.len() > kept).then_some("RESULT_TRUNCATED")
    };
    let fetched = answer.cache_status == Delivery::Fetched;
    let bytes = answer.record.evidence.iter().map(|receipt| receipt.size_bytes).sum();
    let (calls, bytes) = if fetched { (2, bytes) } else { (0, 0) };
    Ok(Outcome::found(drafts, gap).read(calls, answer.record.rows.len(), bytes))
}

struct Read<'a> {
    recipe: &'static Recipe,
    answer: &'a Answer,
    place: Geography,
    year: i32,
    sample: bool,
}

impl Read<'_> {
    /// What tells the size of a group, and its unit in a sentence.
    fn metric(&self) -> (&'static str, &'static str, &'static str) {
        match self.recipe.metric() {
            "production_tonnes" => ("production_tonnes", "Producción", "toneladas"),
            "registrations" => ("registrations", "Registros", "registros"),
            _ => ("contracts", "Contratos", "contratos"),
        }
    }

    fn size(&self, row: &Row) -> Decimal {
        row.number(self.recipe.metric()).unwrap_or_default()
    }

    fn labels<'r>(&'r self, row: &'r Row) -> impl Iterator<Item = (&'static str, Option<&'r str>)> {
        self.recipe.dimensions().map(|name| (name, row.label(name)))
    }

    /// The same group has the same key in every department and year.
    fn key(&self, row: &Row) -> String {
        json!(self.labels(row).map(|(_, label)| label).collect::<Vec<_>>()).to_string()
    }

    fn locator(&self, record: &str) -> Result<Locator> {
        let receipts = &self.answer.record.evidence;
        let receipt = receipts.iter().find(|receipt| receipt.year == self.year);
        let receipt = receipt.ok_or_else(|| unknown("reading"))?;
        let at = At::parse(&receipt.retrieved_at).ok_or_else(|| unknown("reading time"))?;
        let source = format!("socrata:{}", self.recipe.dataset);
        let mut locator =
            Locator::new(source, &receipt.revision_id, at, record).url(self.recipe.source_url());
        locator.content_sha256 = Some(receipt.body_sha256.clone());
        locator.query_sha256 = Some(sha256(json!(receipt.query).to_string()));
        Ok(locator)
    }

    fn whole(&self, want: Want, groups: usize, kept: usize) -> Result<Draft> {
        let record = format!("{}:{}:{}", self.recipe.id, self.place.code, self.year);
        let empty = &self.answer.record.empty_periods;
        let empty = empty.iter().map(ToString::to_string).collect::<Vec<_>>().join(" y ");
        let label = format!("{}, {}", want.label(), self.place.name);
        let mut draft = Draft::new(Kind::SectorRead, &label, self.locator(&record)?)
            .facts([
                Fact::number("year", "Año", Some(self.year), ""),
                Fact::number("group_count", "Grupos de ese año", Some(groups), ""),
                Fact::number("retained_groups", "Grupos guardados", Some(kept), ""),
                Fact::flag("truncated", "Había más", groups > kept),
                Fact::text("cache_status", "Lectura", Some(self.answer.cache_status.as_str())),
                Fact::text("empty_periods", "Años sin datos", Some(empty)),
            ])
            .limits(limits(want))
            .sample(self.sample);
        draft.geography = Some(self.place.clone());
        draft.period = Some(self.year.to_string());
        Ok(draft)
    }

    fn group(&self, row: &Row, before: Option<&&Row>) -> Result<Draft> {
        let (metric, name, unit) = self.metric();
        // A code is only useful to whoever joins tables, so the label leaves it out.
        let label: Vec<&str> = self
            .labels(row)
            .filter(|(name, _)| !name.ends_with("_code"))
            .map(|(_, label)| label.unwrap_or("Sin nombre en la fuente"))
            .collect();
        let mut facts = vec![
            Fact::number("value", name, row.number(metric), unit),
            Fact::number("year", "Año", Some(self.year), ""),
            Fact::number("records", "Filas de la fuente", Some(row.records), ""),
            Fact::number(
                "prior_value",
                &format!("{name} en {}", self.year - 1),
                before.and_then(|row| row.number(metric)),
                unit,
            ),
            Fact::number("prior_year", "Año anterior", before.map(|_| self.year - 1), ""),
        ];
        let extra = EXTRA.iter().filter(|(field, ..)| row.values.contains_key(*field));
        facts.extend(
            extra.map(|(field, name, unit)| Fact::number(field, name, row.number(field), unit)),
        );
        let codes = self.labels(row).filter(|(name, _)| name.ends_with("_code"));
        facts.extend(codes.map(|(name, code)| Fact::text(name, "Código en la fuente", code)));
        let record = format!("group:{}", self.key(row));
        let mut draft = Draft::new(Kind::Group, &label.join(", "), self.locator(&record)?)
            .facts(facts)
            .sample(self.sample);
        draft.geography = Some(self.place.clone());
        draft.period = Some(self.year.to_string());
        Ok(draft)
    }
}

/// What the totals of each sector do not say.
fn limits(want: Want) -> &'static [&'static str] {
    match want {
        Want::Crops => &[
            "Es lo que se cosechó, no lo que se vendió.",
            "No sumes estados ni ciclos distintos del mismo cultivo.",
        ],
        Want::Tourism => &[
            "Cuenta los que se registraron ese año, no todos los que funcionan hoy.",
            "Un registro puede estar en más de un grupo.",
        ],
        Want::Sectors => &[
            "Es el sector de la entidad que compra, no el del producto ni el del proveedor.",
            "El departamento es el de la entidad, no el lugar donde se cumple el contrato.",
        ],
        _ => &[
            "Son contratos firmados. No dicen qué está abierto hoy ni cuánto se ha pagado.",
            "El departamento es el de la entidad, no el lugar donde se cumple el contrato.",
        ],
    }
}
