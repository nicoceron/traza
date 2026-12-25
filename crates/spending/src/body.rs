//! Who reports. Municipalities and departments have a code that comes from the one of the DANE,
//! so a place leads to its accounts without asking anybody.

use traza_territory::places::{self, Level, Place};

/// What the codes of a level of government begin with.
pub const fn prefix(level: Level) -> &'static str {
    match level {
        Level::Department => "11",
        _ => "21",
    }
}

/// The code of a place. Bogotá reports as a municipality, and San Andrés as a department.
pub fn code(place: &Place) -> Option<String> {
    let place = reporting(place);
    match place.level {
        Level::Department => Some(format!("11{0}{0}000", place.code)),
        // The last two digits of a municipality come before its whole code.
        Level::Municipality => Some(format!("21{}{}", &place.code[3..], place.code)),
        Level::Center => None,
    }
}

/// The place whose government spends the money of another. Both pages of Bogotá are about one
/// city, and nobody governs the municipality of San Andrés but its department.
pub fn reporting(place: &Place) -> &Place {
    let other = match place.code {
        "11" => "11001",
        "88001" => "88",
        _ => return place,
    };
    places::get(other).unwrap_or(place)
}

/// The place that a code belongs to, when it is a municipality or a department.
pub fn place(code: &str) -> Option<&'static Place> {
    if code.len() != 9 || !code.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    let own = match &code[..2] {
        "21" => &code[4..],
        "11" => &code[2..4],
        _ => return None,
    };
    places::get(own).filter(|found| self::code(found).as_deref() == Some(code))
}

/// `/markets/05001/dinero`
pub fn href(place: &Place) -> String {
    format!("{}/dinero", reporting(place).href())
}

/// `del municipio de Medellín`, to complete a sentence.
pub fn belonging(place: &Place) -> String {
    match place.level {
        _ if place.is_bogota() => "de Bogotá".into(),
        Level::Department => format!("del departamento de {}", place.short()),
        _ => format!("del municipio de {}", place.name),
    }
}
