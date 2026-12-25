//! Reads the population table of the planning office and joins it to the limits of its zones.
//!
//! The whole edition is reviewed, not only the year that is used: every row has to add up by sex
//! and by age, and every year has to have the same zones.

use std::{
    collections::{BTreeMap, BTreeSet},
    io::Cursor,
};

use calamine::{Data, Ods, Reader as _, open_workbook_from_rs};
use serde_json::{Map, Value};
use traza_kit::{Error, Result};
use traza_net::{Fetch, Net};

use super::broken;
use crate::{
    builder::Published,
    layers::{AGES, Layer, Table, total_of},
    manifest::{Acquisition, Join},
};

const LARGEST: usize = 8 * 1024 * 1024;
const YEARS: std::ops::RangeInclusive<i64> = 2005..=2035;
const NAMES: [&str; 4] =
    ["Nombre UPZ", "Nombre Localidad", "Nombre municipio", "Nombre Departamento"];

/// The zones of the year in use, by code.
pub(super) struct Zones {
    table: &'static Table,
    rows: BTreeMap<String, Map<String, Value>>,
    joined: BTreeSet<String>,
}

pub(super) async fn fetch(net: &Net, table: &'static Table) -> Result<Zones> {
    let address = table.url.parse().map_err(Error::internal)?;
    let reply = net.get(Fetch::new(address).bulk().max_bytes(LARGEST).timeout(120)).await?;
    if reply.sha256 != table.sha256 || reply.bytes.len() as u64 != table.bytes {
        return Err(broken(
            "GEO_POPULATION_FILE_CHANGED",
            "La tabla de población no es la edición revisada.",
        ));
    }
    review(read(&reply.bytes, table)?, table)
}

/// Rows of the sheet, by the name of each column.
fn read(bytes: &[u8], table: &Table) -> Result<Vec<Map<String, Value>>> {
    let unreadable = || broken("GEO_POPULATION_SHEET_CHANGED", "No se pudo abrir la tabla.");
    let mut book: Ods<_> = open_workbook_from_rs(Cursor::new(bytes)).map_err(|_| unreadable())?;
    let sheet = book.worksheet_range(table.sheet).map_err(|_| unreadable())?;
    let mut rows = sheet.rows();
    let names: Vec<String> =
        rows.next().ok_or_else(unreadable)?.iter().map(|cell| cell.to_string()).collect();
    let row = |cells: &[Data]| {
        let named = names.iter().zip(cells).filter(|(name, _)| !name.is_empty());
        named.map(|(name, cell)| (name.clone(), plain(cell))).collect::<Map<_, _>>()
    };
    Ok(rows.map(row).filter(|row| row.values().any(|value| !value.is_null())).collect())
}

fn plain(cell: &Data) -> Value {
    match cell {
        Data::Int(number) => (*number).into(),
        Data::Float(number) if number.fract() == 0.0 => (*number as i64).into(),
        Data::Float(number) => (*number).into(),
        Data::String(text) => text.trim().into(),
        _ => Value::Null,
    }
}

/// Accepts the whole edition and keeps the zones of its year.
fn review(rows: Vec<Map<String, Value>>, table: &'static Table) -> Result<Zones> {
    let refused = |code| broken(code, "La tabla de población no pasó la revisión.");
    if rows.len() != table.input_rows {
        return Err(refused("GEO_POPULATION_ROW_COUNT"));
    }
    let columns = columns();
    let mut years: BTreeMap<i64, BTreeSet<String>> = BTreeMap::new();
    let mut kept = BTreeMap::new();
    for mut row in rows {
        if row.len() != columns.len() || !columns.iter().all(|name| row.contains_key(name)) {
            return Err(refused("GEO_POPULATION_SCHEMA_CHANGED"));
        }
        let year = whole(&row, "AÑO")?;
        let in_scope = YEARS.contains(&year)
            && whole(&row, "Departamento")? == 11
            && whole(&row, "Municipio")? == 11_001
            && row["Área"] == table.scope;
        if !in_scope {
            return Err(refused("GEO_POPULATION_SCOPE_CHANGED"));
        }
        let named = NAMES.iter().all(|name| {
            row[*name].as_str().is_some_and(|text| (1..=120).contains(&text.chars().count()))
        });
        if !named || !(1..=20).contains(&whole(&row, "Código Localidad")?) {
            return Err(refused("GEO_POPULATION_IDENTITY_INVALID"));
        }
        let code = code(&row["Código UPZ"])?;
        if !years.entry(year).or_default().insert(code.clone()) {
            return Err(refused("GEO_POPULATION_DUPLICATE"));
        }
        if !adds_up(&row)? {
            return Err(refused("GEO_POPULATION_TOTAL_MISMATCH"));
        }
        if year == table.year {
            row.insert("Código UPZ".into(), code.clone().into());
            kept.insert(code, row);
        }
    }
    let same = years.values().all(|codes| codes.iter().eq(kept.keys()));
    if !years.keys().copied().eq(YEARS) || kept.len() != table.zones || !same {
        return Err(refused("GEO_POPULATION_YEAR_COVERAGE"));
    }
    Ok(Zones { table, rows: kept, joined: BTreeSet::new() })
}

fn columns() -> Vec<String> {
    let mut names: Vec<String> = [
        "Departamento",
        "Nombre Departamento",
        "Municipio",
        "Nombre municipio",
        "Código Localidad",
        "Nombre Localidad",
        "Código UPZ",
        "Nombre UPZ",
        "Área",
        "AÑO",
        "Total_Hombres",
        "Total_Mujeres",
        "Total",
    ]
    .map(str::to_owned)
    .into();
    for age in AGES {
        names.extend([format!("Hombres_{age}"), format!("Mujeres_{age}"), total_of(age)]);
    }
    names
}

/// Whether every total is the sum of its parts.
fn adds_up(row: &Map<String, Value>) -> Result<bool> {
    let (mut men, mut women) = (0, 0);
    for age in AGES {
        let (m, w) =
            (whole(row, &format!("Hombres_{age}"))?, whole(row, &format!("Mujeres_{age}"))?);
        if m + w != whole(row, &total_of(age))? {
            return Ok(false);
        }
        men += m;
        women += w;
    }
    Ok(men == whole(row, "Total_Hombres")?
        && women == whole(row, "Total_Mujeres")?
        && men + women == whole(row, "Total")?)
}

fn whole(row: &Map<String, Value>, name: &str) -> Result<i64> {
    let value = match &row[name] {
        Value::Number(number) => number.as_i64(),
        Value::String(text) if text.bytes().all(|b| b.is_ascii_digit()) => text.parse().ok(),
        _ => None,
    };
    value.filter(|value| (0..=10_000_000).contains(value)).ok_or_else(|| {
        broken(
            "GEO_POPULATION_VALUE_INVALID",
            "La tabla de población trae un valor que no es un conteo.",
        )
        .with("column", name)
    })
}

/// The table and the limits write the same code in different ways, such as `007` and `7`.
fn code(value: &Value) -> Result<String> {
    let number = match value {
        Value::Number(number) => number.as_f64().filter(|n| n.fract() == 0.0).map(|n| n as i64),
        Value::String(text) => text.trim().parse().ok(),
        _ => None,
    };
    number
        .filter(|number| (1..=999).contains(number))
        .map(|number| number.to_string())
        .ok_or_else(|| broken("GEO_POPULATION_CODE_INVALID", "Una zona no tiene un código válido."))
}

impl Zones {
    /// Replaces the columns of each limit with the figures of its zone.
    pub(super) fn join(&mut self, page: &mut [Published]) -> Result<()> {
        for limit in page {
            let field = |name: &str| limit.properties.get(name).unwrap_or(&Value::Null);
            let code = code(field(self.table.code_field))?;
            let named = field(self.table.name_field).as_str().is_some_and(|n| !n.trim().is_empty());
            if !named {
                return Err(broken(
                    "GEO_POPULATION_BOUNDARY_NAME_MISSING",
                    "Uno de los límites no tiene nombre.",
                ));
            }
            let row = self.rows.get(&code).ok_or_else(|| {
                broken(
                    "GEO_POPULATION_BOUNDARY_UNMATCHED",
                    "Uno de los límites no está en la tabla de población.",
                )
            })?;
            if !self.joined.insert(code) {
                return Err(broken(
                    "GEO_POPULATION_BOUNDARY_DUPLICATE",
                    "Dos límites tienen el mismo código.",
                ));
            }
            limit.properties.clone_from(row);
        }
        Ok(())
    }

    /// Proof of the join. Every zone of the table has to have found its limits.
    pub(super) fn record(self, layer: &Layer, acquisition: &Acquisition) -> Result<Join> {
        if self.joined.len() != self.rows.len() {
            return Err(broken(
                "GEO_POPULATION_TABLE_UNMATCHED",
                "Hay zonas de la tabla de población sin límites.",
            ));
        }
        Join::new(self.table, layer, acquisition)
    }
}
