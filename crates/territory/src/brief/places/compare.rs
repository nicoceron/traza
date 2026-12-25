//! The chosen rows of each place, and what their figures say side by side.

use std::collections::HashMap;

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_kit::{canonical, digest};

use super::{Availability, Captured, Comparability, Compared, Figure, GroupSelection};
use crate::{
    dane::{Row, RowKey, Table},
    places::Place,
};

/// A share of its own department, which only compares inside the same department.
const SHARE_OF_PARENT: &str = "department_value_added_share_percent";

/// The chosen rows of one table for one place.
pub struct Side {
    published: bool,
    pub rows: Vec<Row>,
    index: HashMap<RowKey, Vec<usize>>,
}

impl Side {
    pub fn read(
        table: &Table,
        place: &Place,
        group: &GroupSelection,
        until: Option<NaiveDate>,
    ) -> Self {
        let all = table.rows(place, until);
        let published = !all.is_empty();
        let rows: Vec<Row> = all
            .into_iter()
            .filter(|row| {
                let (period, dimension) = table.key(row);
                group.periods.iter().any(|chosen| *chosen == period)
                    && dimension.is_none_or(|name| group.dimensions.iter().any(|d| *d == name))
            })
            .collect();
        let mut index: HashMap<RowKey, Vec<usize>> = HashMap::new();
        for (position, row) in rows.iter().enumerate() {
            index.entry(table.key(row)).or_default().push(position);
        }
        Self { published, rows, index }
    }

    fn observe(&self, key: &RowKey) -> (Availability, Option<&Row>) {
        if !self.published {
            return (Availability::NotPublished, None);
        }
        match self.index.get(key).map(Vec::as_slice) {
            None | Some([]) => (Availability::NoPeriod, None),
            Some([only]) => (Availability::Observed, Some(&self.rows[*only])),
            Some(_) => (Availability::Ambiguous, None),
        }
    }

    pub fn capture(&self, table: &Table) -> Captured {
        let rows: Vec<String> = self.rows.iter().map(|row| row.text.get().to_owned()).collect();
        Captured {
            projection_id: table.id.into(),
            definition_json: table.definition_text.into(),
            meaning_json: table.meaning_text.into(),
            supplement_json: canonical(&table.method()),
            rows_sha256: digest(&rows),
            rows_json: rows,
        }
    }
}

/// Subtracts the second figure from the first when both mean the same thing.
fn figure(
    table: &Table,
    field: &str,
    left: Option<&Row>,
    right: Option<Option<&Row>>,
    same_parent: bool,
) -> Figure {
    let number = |row: Option<&Row>| row.and_then(|row| row.number(field));
    let (first, second) = (number(left), right.and_then(number));
    let same_basis = || {
        let value = |row: Option<&Row>, name: &str| row.and_then(|row| row.get(name)).cloned();
        table.basis.iter().all(|name| value(left, name) == value(right.flatten(), name))
    };
    let status = if table.context {
        Comparability::Context
    } else if right.is_none() {
        Comparability::Single
    } else if field == SHARE_OF_PARENT && !same_parent {
        Comparability::OtherParent
    } else if first.is_none() || second.is_none() {
        Comparability::Missing
    } else if !same_basis() {
        Comparability::OtherBasis
    } else {
        Comparability::Comparable
    };
    let difference = match (status, first, second) {
        (Comparability::Comparable, Some(first), Some(second)) => first.checked_sub(second),
        _ => None,
    };
    let text = |value: Option<Decimal>| value.map(|value| value.to_string());
    Figure {
        field: field.into(),
        left: text(first),
        right: text(second),
        difference: text(difference),
        status,
    }
}

/// Every chosen period and part of a table, with both places side by side.
pub fn compare(
    table: &Table,
    group: &GroupSelection,
    sides: &[Side],
    same_parent: bool,
) -> Vec<Compared> {
    let dimensions: Vec<Option<String>> = if group.dimensions.is_empty() {
        vec![None]
    } else {
        group.dimensions.iter().map(|value| Some(value.to_string())).collect()
    };
    let mut rows = Vec::new();
    for period in &group.periods {
        for dimension in &dimensions {
            let key = (period.to_string(), dimension.clone());
            let (left_state, left) = sides[0].observe(&key);
            let right = sides.get(1).map(|side| side.observe(&key));
            let values = group
                .fields
                .iter()
                .map(|field| figure(table, field, left, right.map(|(_, row)| row), same_parent));
            rows.push(Compared {
                projection_id: table.id.into(),
                period: key.0,
                dimension: key.1,
                left_state,
                right_state: right.map(|(state, _)| state),
                values: values.collect(),
            });
        }
    }
    rows
}
