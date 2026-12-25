//! Facilities: how many of each kind.

use traza_kit::Result;

use super::{Asked, Outcome, Tally, total};

pub(super) fn read(asked: &Asked<'_>) -> Result<Outcome> {
    let (mut count, mut ids) = (0_u64, asked.list());
    let (mut group, mut subgroup) = (Tally::default(), Tally::default());
    asked.each(&["group", "subgroup"], |found| {
        count += 1;
        group.add(found.text(0), 1.0);
        subgroup.add(found.text(1), 1.0);
        if let Some(ids) = &mut ids {
            ids.push(found.id());
        }
        Ok(())
    })?;
    let named = |tally: Tally, name: &str, label: &str| {
        let field = asked.layer.known_field(name)?;
        Ok::<_, traza_kit::Error>(tally.named(field, name, label, "sitios", 24, None))
    };
    Ok(Outcome {
        count,
        totals: vec![total("sites", "Equipamientos", Some(count as f64), "sitios")],
        distributions: vec![
            named(group, "group", "Por grupo")?,
            named(subgroup, "subgroup", "Por subgrupo")?,
        ],
        ids,
        ..Outcome::default()
    })
}
