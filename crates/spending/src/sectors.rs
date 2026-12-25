//! Sectors of public investment. The national planning department numbers them, and the number is
//! how the code of every product begins.

/// From its classification of programmes.
const SECTORS: [(&str, &str); 31] = [
    ("01", "Congreso"),
    ("02", "Presidencia"),
    ("03", "Planeación"),
    ("04", "Información estadística"),
    ("05", "Empleo público"),
    ("11", "Relaciones exteriores"),
    ("12", "Justicia y del derecho"),
    ("13", "Hacienda"),
    ("15", "Defensa y policía"),
    ("17", "Agricultura y desarrollo rural"),
    ("19", "Salud y protección social"),
    ("21", "Minas y energía"),
    ("22", "Educación"),
    ("23", "Tecnologías y comunicaciones"),
    ("24", "Transporte"),
    ("25", "Organismos de control"),
    ("27", "Rama judicial"),
    ("28", "Registraduría"),
    ("29", "Fiscalía"),
    ("32", "Ambiente y desarrollo sostenible"),
    ("33", "Cultura"),
    ("35", "Comercio, industria y turismo"),
    ("36", "Trabajo"),
    ("37", "Interior"),
    ("39", "Ciencia, tecnología e innovación"),
    ("40", "Vivienda, ciudad y territorio"),
    ("41", "Inclusión social y reconciliación"),
    ("42", "Inteligencia"),
    ("43", "Deporte y recreación"),
    ("44", "Justicia Especial para la Paz"),
    ("45", "Gobierno territorial"),
];

/// What a sector pays for, where its name does not say it.
pub const fn meaning(code: &str) -> Option<&'static str> {
    match code.as_bytes() {
        b"24" => Some("Vías y movilidad"),
        b"40" => Some("Vivienda, agua potable y saneamiento"),
        b"41" => Some("Víctimas, primera infancia y adultos mayores"),
        b"45" => Some("Convivencia, riesgo de desastres y gestión de la administración"),
        _ => None,
    }
}

pub fn name(code: &str) -> String {
    let known = SECTORS.iter().find(|(known, _)| *known == code);
    known.map_or_else(|| format!("Sector {code}"), |(_, name)| (*name).to_owned())
}

/// The sector of a product such as `2201071`.
pub fn of_product(product: &str) -> Option<&str> {
    product.get(..2).filter(|code| code.bytes().all(|b| b.is_ascii_digit()))
}
