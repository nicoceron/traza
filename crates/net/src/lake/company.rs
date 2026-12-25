//! How a table tells a company from a person when all it has is a number.

use rusqlite::{Connection, Result, functions::FunctionFlags};
use traza_kit::nit;

/// Test for a column of text, in the language of the portal. The tax office gives companies nine
/// digits that start with eight or nine. Personal numbers such as 80.123.456 start alike and have
/// fewer, so all the digits are counted in each way of writing them.
pub fn written(field: &str) -> String {
    let like = |shapes: &[&str]| {
        let both = shapes.iter().flat_map(|shape| ['8', '9'].map(|first| (first, shape)));
        let tests = both.map(|(first, shape)| format!("{field} like '{first}{shape}'"));
        tests.collect::<Vec<_>>().join(" or ")
    };
    let without = |marks: &[&str]| {
        let tests = marks.iter().map(|mark| format!("{field} not like '%{mark}%'"));
        tests.collect::<Vec<_>>().join(" and ")
    };
    // 900123456, 9001234568, 900123456-8, 900.123.456 and 900.123.456-8.
    format!(
        "((({}) and {} or {}) and {} or {})",
        like(&["________", "_________"]),
        without(&["-"]),
        like(&["________-_"]),
        without(&[".", ",", " "]),
        like(&["__.___.___", "__.___.___-_"]),
    )
}

/// The same test for a stored table, as the function `is_company`.
pub(super) fn teach(connection: &Connection) -> Result<()> {
    let same = FunctionFlags::SQLITE_UTF8 | FunctionFlags::SQLITE_DETERMINISTIC;
    connection.create_scalar_function("is_company", 1, same, |context| {
        let number = context.get::<Option<String>>(0)?;
        Ok(number.is_some_and(|number| nit::company(&number).is_some()))
    })
}
