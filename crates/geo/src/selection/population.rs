//! Whole zones of the population projection. Nobody is split between two sides of a circle.

use traza_kit::Result;

use super::{Asked, Outcome, Sums, total};

pub(super) fn read(asked: &Asked<'_>) -> Result<Outcome> {
    let layer = asked.layer;
    let ages: Vec<&str> = layer
        .fields
        .iter()
        .map(|field| field.name.as_str())
        .filter(|name| name.starts_with("age_"))
        .collect();
    let names = [&["persons", "men", "women"][..], &ages].concat();
    let mut sums = Sums::new(&names);
    let (mut count, mut ids) = (0_u64, asked.list());
    asked.each(&names, |found| {
        count += 1;
        sums.add(found);
        if let Some(ids) = &mut ids {
            ids.push(found.id());
        }
        Ok(())
    })?;
    let scope = if asked.circle.is_some() {
        "UPZ completas seleccionadas."
    } else {
        "112 UPZ de la Cabecera Municipal."
    };
    let part = |name, label, columns: &[&str]| {
        sums.parts(layer, name, label, "personas", columns, Some(scope))
    };
    Ok(Outcome {
        count,
        totals: vec![
            total("zones", "UPZ completas", Some(count as f64), "UPZ"),
            total(
                "persons",
                "Población proyectada 2026 de UPZ completas",
                sums.get("persons"),
                "personas",
            ),
            total("men", "Hombres proyectados 2026", sums.get("men"), "personas"),
            total("women", "Mujeres proyectadas 2026", sums.get("women"), "personas"),
        ],
        distributions: vec![
            part("sex", "Proyección 2026 por sexo, UPZ completas", &["men", "women"])?,
            part("age", "Proyección 2026 por edad, UPZ completas", &ages)?,
        ],
        ids,
        ..Outcome::default()
    })
}
