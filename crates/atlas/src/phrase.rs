//! Says in Spanish what a column means: `Nombre del municipio`, `Cantidad de estudiantes`,
//! `Tipo de contrato`.

use crate::{
    model::{Privacy, Role, Thing, Trait},
    table::Mapped,
    title::accented,
};

/// What a column means and what tells it from a similar one.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Phrase {
    pub text: String,
    pub detail: Option<String>,
}

/// Statements that are complete without the thing they talk about.
const ALONE: &[&str] = &[
    "clasificada",
    "confidencialidad",
    "contacto",
    "criticidad",
    "dato",
    "datos_personales",
    "digito_verificacion",
    "disponibilidad",
    "disponible",
    "disposicion",
    "excepcion",
    "fundamento",
    "geometria",
    "integridad",
    "lugar_consulta",
    "marca",
    "medio_conservacion",
    "novedad",
    "origen_dato",
    "plazo_reserva",
    "proceso",
    "publicada",
    "reservada",
    "retencion",
    "tecnico",
    "ubicacion",
    "unidad",
];

/// Statements about many things at once: `Cantidad de estudiantes`.
const MANY: &[&str] =
    &["cantidad", "maximo", "mediana", "minimo", "porcentaje", "promedio", "tasa"];

/// Things that say nothing when a sentence names them.
const VAGUE: &[&str] = &["indicador", "informacion"];

/// Things that are measured and not counted.
const MASS: &[&str] = &[
    "agua",
    "aire",
    "aseo",
    "comercio_exterior",
    "energia",
    "gas",
    "poblacion",
    "sangre",
    "telecomunicacion",
];

/// Reads a column in a table about `subject`, which needs no repeating. `None` when nobody knows
/// what it means.
pub fn phrase(column: &Mapped, subject: Option<&Thing>) -> Option<Phrase> {
    let says = column.says?;
    let text = match column.thing.filter(|thing| named(says, thing, subject)) {
        None => says.label.to_owned(),
        Some(thing) if MANY.contains(&says.id) => {
            let things = lower(thing.label);
            let things = if MASS.contains(&thing.id) { things } else { plural(&things) };
            format!("{} de {things}", says.label)
        }
        Some(thing) if says.role == Role::Class && says.id != "estado" => {
            format!("{} de {}", says.label, lower(thing.label))
        }
        Some(thing) => format!("{} {}", says.label, of(&lower(thing.label))),
    };
    let detail = [column.detail.as_str(), column.period.as_deref().unwrap_or_default()];
    let detail = detail.into_iter().filter(|part| !part.is_empty()).collect::<Vec<_>>().join(", ");
    Some(Phrase { text, detail: (!detail.is_empty()).then(|| accented(&detail)) })
}

fn named(says: &Trait, thing: &Thing, subject: Option<&Thing>) -> bool {
    let known = subject.is_some_and(|subject| subject.id == thing.id);
    let tells = matches!(says.role, Role::Key | Role::Name | Role::Measure);
    !ALONE.contains(&says.id) && !VAGUE.contains(&thing.id) && (!known || tells)
}

/// How the published text becomes a value.
pub fn form(convert: &str) -> &'static str {
    match convert {
        "anio" => "Año",
        "area" => "Área",
        "bpin" => "Código BPIN",
        "categoria" => "Categoría",
        "cie10" => "Código CIE-10",
        "ciiu" => "Código CIIU",
        "codigo" => "Código",
        "correo" => "Correo",
        "cups" => "Código CUPS",
        "decimal" => "Número",
        "dia" => "Día",
        "dinero" => "Pesos",
        "direccion" => "Dirección",
        "documento" => "Documento",
        "enlace" => "Enlace",
        "entero" => "Número entero",
        "fecha" => "Fecha",
        "geometria" => "Figura en el mapa",
        "hora" => "Hora",
        "latitud" | "longitud" => "Grados",
        "mes" => "Mes",
        "nit" => "NIT sin dígito",
        "periodo" => "Periodo",
        "porcentaje" => "Porcentaje",
        "punto" => "Punto en el mapa",
        "sexo" => "Mujer u hombre",
        "si_no" => "Sí o no",
        "telefono" => "Teléfono",
        "unspsc" => "Código UNSPSC",
        _ => "Texto",
    }
}

/// Why a column stays with its publisher or comes only in part.
pub fn kept(column: &Mapped) -> Option<&'static str> {
    match column.privacy {
        Privacy::Personal => Some("No se trae, señala a una persona"),
        Privacy::Sensitive => Some("Solo en totales, es un dato sensible"),
        Privacy::Mixed => Some("Solo de empresas"),
        Privacy::Open if column.role() == Some(Role::Tech) => Some("No se trae, es del sistema"),
        Privacy::Open => None,
    }
}

fn lower(label: &str) -> String {
    let mut letters = label.chars();
    letters.next().map(|first| first.to_lowercase().collect::<String>()).unwrap_or_default()
        + letters.as_str()
}

/// `de la empresa`, `del municipio`, `de los hombres`.
fn of(thing: &str) -> String {
    let noun = thing.split([' ', ',']).next().unwrap_or_default();
    match noun {
        "hombres" => format!("de los {thing}"),
        "mujeres" => format!("de las {thing}"),
        "madre" | "sede" | "especie" | "sangre" | "serie" => format!("de la {thing}"),
        // Feminine words that start with a stressed `a` take the masculine article.
        "programa" | "sistema" | "área" | "agua" => format!("del {thing}"),
        "internet" => format!("de {thing}"),
        _ if ["a", "ión", "ad", "ud"].iter().any(|end| noun.ends_with(end)) => {
            format!("de la {thing}")
        }
        _ => format!("del {thing}"),
    }
}

/// `servidores públicos o trabajadores`, `prestadores de salud`.
fn plural(thing: &str) -> String {
    let mut words = Vec::new();
    let mut whole = false;
    for word in thing.split(' ') {
        whole |= matches!(word, "de" | "del" | "en");
        let (bare, comma) = word.strip_suffix(',').map_or((word, ""), |bare| (bare, ","));
        words.push(if whole || matches!(bare, "o" | "y") || bare.ends_with('s') {
            word.to_owned()
        } else if let Some(root) = bare.strip_suffix("ión") {
            format!("{root}iones{comma}")
        } else if bare.ends_with(['a', 'e', 'i', 'o', 'u']) {
            format!("{bare}s{comma}")
        } else {
            format!("{bare}es{comma}")
        });
    }
    words.join(" ")
}
