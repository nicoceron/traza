//! Departments, by the code DANE gives them and as SECOP II writes them, and names of towns.

use traza_kit::text::fold;

use crate::names::title;

pub const DEPARTMENTS: [(&str, &str); 33] = [
    ("05", "Antioquia"),
    ("08", "Atlántico"),
    ("11", "Bogotá"),
    ("13", "Bolívar"),
    ("15", "Boyacá"),
    ("17", "Caldas"),
    ("18", "Caquetá"),
    ("19", "Cauca"),
    ("20", "Cesar"),
    ("23", "Córdoba"),
    ("25", "Cundinamarca"),
    ("27", "Chocó"),
    ("41", "Huila"),
    ("44", "La Guajira"),
    ("47", "Magdalena"),
    ("50", "Meta"),
    ("52", "Nariño"),
    ("54", "Norte de Santander"),
    ("63", "Quindío"),
    ("66", "Risaralda"),
    ("68", "Santander"),
    ("70", "Sucre"),
    ("73", "Tolima"),
    ("76", "Valle del Cauca"),
    ("81", "Arauca"),
    ("85", "Casanare"),
    ("86", "Putumayo"),
    ("88", "San Andrés, Providencia y Santa Catalina"),
    ("91", "Amazonas"),
    ("94", "Guainía"),
    ("95", "Guaviare"),
    ("97", "Vaupés"),
    ("99", "Vichada"),
];

/// Words of town names that sources write without their accents.
const ACCENTS: [&str; 20] = [
    "Aburrá",
    "Andrés",
    "Antioqueño",
    "Chinchiná",
    "Cúcuta",
    "Facatativá",
    "Fusagasugá",
    "Ibagué",
    "Itagüí",
    "José",
    "Magangué",
    "Medellín",
    "Montería",
    "Ocaña",
    "Popayán",
    "Quibdó",
    "Tuluá",
    "Túquerres",
    "Urabá",
    "Zipaquirá",
];

pub fn department(code: &str) -> Option<&'static str> {
    DEPARTMENTS.iter().find(|(known, _)| *known == code).map(|(_, name)| *name)
}

/// The usual name of a department that a source wrote in its own way.
pub fn usual(text: &str) -> String {
    let wanted = fold(text);
    if wanted.contains("bogota") {
        return "Bogotá".into();
    }
    let known = DEPARTMENTS.iter().find(|(_, name)| fold(name) == wanted);
    known.map_or_else(|| title(text), |(_, name)| (*name).to_owned())
}

/// The usual name of a town, or of the chamber of commerce of a region.
pub fn town(text: &str) -> String {
    if fold(text).starts_with("bogota") {
        return "Bogotá".into();
    }
    let accented = |word: &str| {
        let wanted = fold(word);
        let known = ACCENTS.iter().find(|name| fold(name) == wanted);
        known.map_or_else(|| word.to_owned(), |name| (*name).to_owned())
    };
    title(text).split(' ').map(accented).collect::<Vec<_>>().join(" ")
}

/// `Medellín, Antioquia`, or only one of them when both are the same place.
pub fn located(city: Option<&str>, department: Option<&str>) -> Option<String> {
    let (city, department) = (city.map(town), department.map(usual));
    match (city, department) {
        (Some(city), Some(department)) if fold(&city) != fold(&department) => {
            Some(format!("{city}, {department}"))
        }
        (city, department) => city.or(department),
    }
}

/// The name as SECOP II publishes it, in both of the letter cases it uses.
pub fn published(code: &str) -> Option<[String; 2]> {
    let name = if code == "11" { "Distrito Capital de Bogotá" } else { department(code)? };
    Some([name.to_owned(), name.to_uppercase()])
}
