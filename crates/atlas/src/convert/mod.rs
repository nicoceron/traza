//! Turns what offices publish into values that can be compared: `$1.234.567,00` is a number,
//! `31 de enero de 2024` a date and `5001` the municipality 05001. A value that does not have
//! the form its column should is kept as published and marked, never guessed.

mod date;
mod number;
mod place;

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde_json::Value as Json;
use traza_kit::{fmt, nit, text::fold};

use crate::{model::Privacy, source::Kind, table::Mapped};

/// What a published value says once it is read.
#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    /// Nothing, or a word that means that nothing was written.
    Nothing,
    Text(String),
    Number(Decimal),
    Flag(bool),
    Date(NaiveDate),
    Point {
        lat: f64,
        lon: f64,
    },
    /// It does not have the form its column should. It stays as it was published.
    Odd(String),
    /// About one person. It is never shown or kept.
    Withheld,
}

impl Value {
    /// How a person reads it.
    pub fn show(&self) -> Option<String> {
        Some(match self {
            Self::Nothing | Self::Withheld => return None,
            Self::Text(text) | Self::Odd(text) => text.clone(),
            Self::Number(number) => fmt::dec(*number, 2),
            Self::Flag(yes) => if *yes { "Sí" } else { "No" }.to_owned(),
            Self::Date(date) => traza_kit::time::date(*date),
            Self::Point { lat, lon } => format!("{lat:.5}, {lon:.5}"),
        })
    }

    fn or_odd(value: Option<Self>, text: &str) -> Self {
        value.unwrap_or_else(|| Self::Odd(text.to_owned()))
    }
}

/// Words that offices write where they have nothing to say.
const NOTHING: &[&str] = &[
    "-",
    "--",
    "---",
    "_",
    ".",
    "*",
    "n/a",
    "na",
    "n.a",
    "n.a.",
    "nd",
    "n.d",
    "n.d.",
    "n/d",
    "s/i",
    "s.i",
    "s.i.",
    "s/d",
    "sd",
    "null",
    "none",
    "nan",
    "#n/a",
    "#n/d",
    "#ref!",
    "#value!",
    "no aplica",
    "no registra",
    "no reporta",
    "no reportado",
    "no reportada",
    "no disponible",
    "no definido",
    "no definida",
    "no especificado",
    "no especificada",
    "no informa",
    "no hay",
    "no tiene",
    "sin informacion",
    "sin dato",
    "sin datos",
    "sin definir",
    "sin especificar",
    "sin registro",
    "sin descripcion",
    "sin establecer",
    "por definir",
    "por establecer",
    "vacio",
    "(en blanco)",
];

/// Reads the values of one column.
pub struct Reader<'a> {
    column: &'a Mapped,
    kind: Kind,
    clues: Clues,
}

/// What the other values of the column tell about how it was written.
#[derive(Debug, Clone, Copy, Default)]
struct Clues {
    /// `12/31/2024` appears, so the month goes first.
    month_first: bool,
    /// Men are `H`, so `M` are women.
    m_is_woman: bool,
    /// `12,5` appears, so the comma marks decimals.
    comma: bool,
}

impl<'a> Reader<'a> {
    pub fn new(column: &'a Mapped, kind: Kind) -> Self {
        Self { column, kind, clues: Clues::default() }
    }

    /// Looks at other values of the column before reading any of them.
    pub fn after<'v>(mut self, values: impl IntoIterator<Item = &'v str>) -> Self {
        for value in values {
            self.clues.month_first |= date::month_first(value);
            self.clues.comma |= number::comma_decimals(value);
            self.clues.m_is_woman |= matches!(&*fold(value.trim()), "h" | "hombre");
        }
        self
    }

    pub fn read(&self, raw: &Json) -> Value {
        if self.withheld() {
            return Value::Withheld;
        }
        match self.column.convert {
            "punto" => return place::point(raw),
            "geometria" => {
                let kind = raw.get("type").and_then(Json::as_str);
                return kind.map_or(Value::Nothing, |kind| Value::Text(kind.to_owned()));
            }
            "enlace" => return link(raw),
            _ => {}
        }
        let written = match raw {
            Json::Null => return Value::Nothing,
            Json::Bool(yes) => return Value::Flag(*yes),
            Json::String(text) => text.split_whitespace().collect::<Vec<_>>().join(" "),
            Json::Number(number) => number.to_string(),
            Json::Array(_) | Json::Object(_) => return Value::Odd(raw.to_string()),
        };
        let folded = fold(&written);
        // "No aplica" is an answer when the question is yes or no.
        let asks = matches!(self.column.convert, "si_no" | "categoria");
        let empty = NOTHING.contains(&folded.as_str()) && !(asks && folded.starts_with("no "));
        if written.is_empty() || empty {
            return Value::Nothing;
        }
        self.value(&written, &folded)
    }

    fn value(&self, written: &str, folded: &str) -> Value {
        let text = || Value::Text(written.to_owned());
        let number = |whole| {
            let read = number::read(written, whole, self.kind, self.clues.comma);
            Value::or_odd(read.map(Value::Number), written)
        };
        match self.column.convert {
            "codigo" => self.code(written),
            "nit" => Value::or_odd(nit::parse(written).map(|nit| Value::Text(nit.base)), written),
            "si_no" => match folded {
                "si" | "s" | "x" | "1" | "1.0" | "true" | "verdadero" | "yes" => Value::Flag(true),
                "no" | "n" | "0" | "0.0" | "false" | "falso" => Value::Flag(false),
                _ => text(),
            },
            "fecha" => {
                let read = date::read(written, self.clues.month_first);
                Value::or_odd(read.map(Value::Date), written)
            }
            "anio" => Value::or_odd(date::year(written).map(Value::Number), written),
            "mes" => Value::or_odd(date::month(folded).map(Value::Number), written),
            "periodo" => Value::or_odd(date::period(folded).map(Value::Text), written),
            "hora" => Value::or_odd(date::hour(folded).map(Value::Text), written),
            "entero" => number(true),
            "dinero" => number(true),
            "decimal" | "porcentaje" | "area" => number(false),
            "latitud" => place::degrees(written, place::Axis::Latitude),
            "longitud" => place::degrees(written, place::Axis::Longitude),
            "sexo" => self.sex(folded).map_or_else(text, |name| Value::Text(name.to_owned())),
            "correo" => {
                let mail = written.to_lowercase();
                let whole = mail.split_once('@').is_some_and(|(_, host)| host.contains('.'));
                if whole { Value::Text(mail) } else { Value::Odd(written.to_owned()) }
            }
            "telefono" => {
                let digits = written.chars().filter(char::is_ascii_digit).count();
                if digits >= 5 { text() } else { Value::Odd(written.to_owned()) }
            }
            "ciiu" => class_code(written, 4),
            "unspsc" => {
                let code = written.rsplit('.').next().unwrap_or(written);
                class_code(code, 8)
            }
            "bpin" => class_code(written, 0),
            "cups" => {
                let code: String = written.chars().filter(|c| c.is_alphanumeric()).collect();
                Value::Text(format!("{code:0>6}").to_uppercase())
            }
            "cie10" => {
                let code: String = written.chars().filter(|c| c.is_alphanumeric()).collect();
                let start = code.chars().next().is_some_and(char::is_alphabetic);
                let whole = start && (3..=4).contains(&code.len());
                if whole {
                    Value::Text(code.to_uppercase())
                } else {
                    Value::Odd(written.to_owned())
                }
            }
            _ => text(),
        }
    }

    fn withheld(&self) -> bool {
        matches!(self.column.privacy, Privacy::Personal | Privacy::Sensitive)
            || matches!(
                self.column.convert,
                "documento" | "delicado" | "fecha_nacimiento" | "omitir"
            )
    }

    /// A code without the decimals a spreadsheet adds nor the zeros it takes away.
    fn code(&self, written: &str) -> Value {
        let code = written.strip_suffix(".0").unwrap_or(written);
        let digits = !code.is_empty() && code.bytes().all(|b| b.is_ascii_digit());
        let size = match self.column.thing.map(|thing| thing.id) {
            Some("departamento") => 2,
            Some("municipio") => 5,
            Some("centro_poblado") => 8,
            _ => 0,
        };
        if size == 0 {
            return Value::Text(code.to_owned());
        }
        match code.len() {
            _ if !digits => Value::Odd(written.to_owned()),
            // The municipality with the three zeros that stand for its main town.
            8 if size == 5 && code.ends_with("000") => Value::Text(code[..5].to_owned()),
            len if len <= size => Value::Text(format!("{code:0>size$}")),
            _ => Value::Odd(written.to_owned()),
        }
    }

    fn sex(&self, folded: &str) -> Option<&'static str> {
        Some(match folded {
            "f" | "femenino" | "femenina" | "mujer" | "mujeres" => "Mujer",
            "h" | "masculino" | "masculina" | "hombre" | "hombres" => "Hombre",
            "m" if self.clues.m_is_woman => "Mujer",
            "m" => "Hombre",
            "intersexual" | "indeterminado" | "no binario" | "otro" => "Otro",
            _ => return None,
        })
    }
}

/// The digits of a national classification, with the zeros a spreadsheet takes away.
///
/// `G4761` and `4761 - Comercio` are both `4761`. A size of zero accepts any length.
fn class_code(written: &str, size: usize) -> Value {
    let from = written.find(|c: char| c.is_ascii_digit()).unwrap_or(written.len());
    let prefix = written[..from].trim();
    let digits: String = written[from..].chars().take_while(char::is_ascii_digit).collect();
    let fits = prefix.len() <= 1
        && !digits.is_empty()
        && (size == 0 || digits.len() <= size && digits.len() + 2 >= size);
    if !fits {
        return Value::Odd(written.to_owned());
    }
    // Families of products end in zeros and classes of activities begin with them.
    Value::Text(if size == 8 { format!("{digits:0<8}") } else { format!("{digits:0>size$}") })
}

/// The portal wraps its links: `{"url": "https://…"}`.
fn link(raw: &Json) -> Value {
    let text = match raw {
        Json::String(text) => text.trim(),
        Json::Object(link) => link.get("url").and_then(Json::as_str).unwrap_or_default().trim(),
        _ => "",
    };
    if text.is_empty() || NOTHING.contains(&fold(text).as_str()) {
        return Value::Nothing;
    }
    let whole = if text.contains("://") { text.to_owned() } else { format!("https://{text}") };
    match url::Url::parse(&whole) {
        Ok(url)
            if matches!(url.scheme(), "http" | "https")
                && url.host_str().is_some_and(|host| host.contains('.')) =>
        {
            Value::Text(url.into())
        }
        _ => Value::Odd(text.to_owned()),
    }
}
