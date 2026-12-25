//! Census blocks: people, homes and how exposed they are.

use traza_kit::Result;

use super::{Asked, Hazard, Outcome, Sums, grow, total};

const SEX: &[&str] = &["men", "women"];
const AGE: &[&str] =
    &["age_1", "age_2", "age_3", "age_4", "age_5", "age_6", "age_7", "age_8", "age_9"];
const EDUCATION: &[&str] =
    &["edu_none", "edu_primary", "edu_secondary", "edu_higher", "edu_postgraduate", "edu_unknown"];
const TYPES: &[&str] =
    &["type_house", "type_apartment", "type_room", "type_indigenous", "type_ethnic", "type_other"];
const OCCUPANCY: &[&str] = &["occ_present", "occ_absent", "occ_temporary", "occ_vacant"];
const STRATA: &[&str] = &[
    "stratum_1",
    "stratum_2",
    "stratum_3",
    "stratum_4",
    "stratum_5",
    "stratum_6",
    "stratum_unknown",
];
const SERVICES: &[&str] =
    &["electricity_yes", "water_yes", "sewer_yes", "gas_yes", "waste_yes", "internet_yes"];

pub(super) fn read(asked: &Asked<'_>, hazards: &[Hazard]) -> Result<Outcome> {
    let names = [
        &["persons", "households", "dwellings"],
        SEX,
        AGE,
        EDUCATION,
        TYPES,
        OCCUPANCY,
        STRATA,
        SERVICES,
    ]
    .concat();
    let mut sums = Sums::new(&names);
    let (mut count, mut area, mut ids) = (0_u64, None, asked.list());
    let mut blocks = Vec::new();
    asked.each(&names, |found| {
        count += 1;
        sums.add(found);
        grow(&mut area, found.area());
        if let Some(ids) = &mut ids {
            ids.push(found.id());
        }
        if !hazards.is_empty() {
            blocks.push((found.place(), found.number(0)));
        }
        Ok(())
    })?;
    let area = area.map(|area| area / 1_000_000.0);
    let persons = sums.get("persons");
    let density = match (persons, area) {
        (Some(persons), Some(area)) if area > 0.0 => Some(persons / area),
        _ => None,
    };
    let layer = asked.layer;
    let part =
        |name, label, unit, columns, note| sums.parts(layer, name, label, unit, columns, note);
    let mut distributions = vec![
        part("sex", "Personas por sexo", "personas", SEX, None)?,
        part("age", "Personas por grupo de edad", "personas", AGE, None)?,
        part(
            "education",
            "Nivel educativo alcanzado",
            "personas",
            EDUCATION,
            Some("Base publicada por el DANE para la pregunta de nivel educativo."),
        )?,
        part("dwelling_type", "Tipo de vivienda", "viviendas", TYPES, None)?,
        part("occupancy", "Condición de ocupación", "viviendas", OCCUPANCY, None)?,
        part(
            "stratum",
            "Estrato de la tarifa de energía",
            "viviendas",
            STRATA,
            Some("Viviendas con energía eléctrica según el estrato reportado."),
        )?,
        part(
            "services",
            "Viviendas con servicios",
            "viviendas",
            SERVICES,
            Some("Cada barra es un conteo independiente. No son partes de un total."),
        )?,
    ];
    let mut outcome = Outcome {
        count,
        totals: vec![
            total("blocks", "Manzanas", Some(count as f64), "manzanas"),
            total("persons", "Personas (2018)", persons, "personas"),
            total("households", "Hogares", sums.get("households"), "hogares"),
            total("dwellings", "Viviendas", sums.get("dwellings"), "viviendas"),
            total("area_km2", "Área de manzanas", area, "km²"),
            total("density", "Densidad sobre área de manzanas", density, "personas/km²"),
        ],
        ids,
        ..Outcome::default()
    };
    for hazard in hazards {
        distributions.push(hazard.expose(&blocks, asked.circle)?);
        if let Some(edition) = hazard.edition() {
            outcome.related.insert(edition.layer.id.clone(), edition.revision().into());
        }
    }
    outcome.distributions = distributions;
    Ok(outcome)
}
