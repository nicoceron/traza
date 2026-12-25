//! Departments, by the code DANE gives them and as SECOP II writes them.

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

pub fn department(code: &str) -> Option<&'static str> {
    DEPARTMENTS.iter().find(|(known, _)| *known == code).map(|(_, name)| *name)
}

/// The name as SECOP II publishes it, in both of the letter cases it uses.
pub fn published(code: &str) -> Option<[String; 2]> {
    let name = if code == "11" { "Distrito Capital de Bogotá" } else { department(code)? };
    Some([name.to_owned(), name.to_uppercase()])
}
