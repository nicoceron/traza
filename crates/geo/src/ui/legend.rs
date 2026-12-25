//! What the colours of a layer mean. One list paints the map, its legend and the bars of the
//! reading, so the three can never disagree.

use serde_json::{Value, json};
use traza_kit::fmt;
use traza_web::{Html, html};

use crate::layers::{Layer, Reading, Theme};

/// From less to more, the ramp of the design system.
const RAMP: [&str; 6] = ["#dcebe3", "#b4d6c5", "#84b9a0", "#549a7c", "#2f7758", "#14523c"];
/// Strata need six steps that can be told apart two by two.
const STRATA: [&str; 6] = ["#8fc0a9", "#6aa68b", "#498a6d", "#2f7055", "#1c573f", "#0e3b2a"];
const QUIET: &str = "#c3ccc7";
/// Under the lines that mark what has no value.
const BLANK: &str = "#e4e9e6";
/// A point is too small for lines.
const BLANK_POINT: &str = "#8b9a94";
const SITE: &str = "#1b659a";

/// One colour and what it stands for.
pub struct Class {
    pub color: &'static str,
    pub label: String,
    /// Stored values it covers: codes, or the lowest number of its range.
    keys: Vec<String>,
}

pub struct Legend {
    /// What is painted and in which unit.
    pub title: String,
    pub classes: Vec<Class>,
    /// Whether the classes go from less to more.
    pub ordered: bool,
    /// Whether the map draws points.
    dots: bool,
    /// How what has no value is called, and the codes that mean it.
    pub missing: Option<(&'static str, &'static [&'static str])>,
}

/// Colours for this many classes, using the whole length of the ramp.
pub fn ramp(classes: usize) -> impl Iterator<Item = &'static str> {
    let last = RAMP.len() - 1;
    (0..classes).map(move |index| match classes {
        1 => RAMP[last / 2 + 1],
        _ => RAMP[(index * last).div_ceil(classes - 1).min(last)],
    })
}

/// Names of consecutive ranges of whole numbers, given where each one begins.
pub fn ranges(starts: &[i64], show: impl Fn(i64) -> String) -> Vec<String> {
    let last = starts.len().saturating_sub(1);
    let name = |(index, start): (usize, &i64)| match starts.get(index + 1) {
        _ if index == last => format!("{} o más", show(*start)),
        Some(next) if next - start == 1 => show(*start),
        Some(next) => format!("{} a {}", show(*start), show(next - 1)),
        None => show(*start),
    };
    starts.iter().enumerate().map(name).collect()
}

/// Ranges of large round numbers, written in a larger unit.
fn wide(starts: &[i64], unit: i64) -> Vec<String> {
    let show = |value: i64| fmt::float(value as f64 / unit as f64, 1);
    let pairs = starts.iter().zip(starts.iter().skip(1).map(Some).chain([None]));
    pairs
        .map(|(start, next)| match next {
            Some(next) if *start == 0 => format!("Menos de {}", show(*next)),
            Some(next) => format!("{} a {}", show(*start), show(*next)),
            None => format!("{} o más", show(*start)),
        })
        .collect()
}

fn steps(layer: &Layer, title: &str, labels: Vec<String>) -> Legend {
    let classes = ramp(labels.len()).zip(labels).zip(layer.breaks);
    Legend {
        title: title.into(),
        classes: classes
            .map(|((color, label), from)| Class { color, label, keys: vec![from.to_string()] })
            .collect(),
        ordered: true,
        dots: false,
        missing: Some(("Sin dato publicado", &[])),
    }
}

/// Classes that are names. Each one lists the codes it covers.
fn names(title: String, classes: &[(&'static str, &str, &[&str])]) -> Legend {
    let class = |(color, label, keys): &(&'static str, &str, &[&str])| Class {
        color,
        label: (*label).into(),
        keys: keys.iter().map(|key| (*key).to_owned()).collect(),
    };
    Legend {
        title,
        classes: classes.iter().map(class).collect(),
        ordered: false,
        dots: false,
        missing: Some(("Sin dato publicado", &[])),
    }
}

impl Legend {
    pub fn of(layer: &Layer) -> Self {
        match layer.reading {
            Reading::CensusBlocks => {
                let labels = ranges(layer.breaks, fmt::int);
                steps(layer, "Personas en cada manzana, censo de 2018", labels)
            }
            Reading::PopulationZones => steps(
                layer,
                "Miles de personas proyectadas para 2026 en cada zona",
                wide(layer.breaks, 1000),
            ),
            Reading::Buildings => {
                let labels = ranges(layer.breaks, fmt::int);
                steps(layer, "Pisos de cada construcción", labels)
            }
            Reading::Events => Self {
                dots: true,
                missing: Some(("Sin gravedad publicada", &[])),
                ..names(
                    "Gravedad de cada siniestro".into(),
                    &[
                        ("#de9d7d", "Solo daños", &["SOLO DANOS"]),
                        ("#c55c2b", "Con heridos", &["CON HERIDOS"]),
                        ("#6f220d", "Con muertos", &["CON MUERTOS"]),
                    ],
                )
            },
            Reading::Sites => Self {
                dots: true,
                missing: None,
                ..names("Sitios de la cartografía del DANE".into(), &[(SITE, "Equipamiento", &[])])
            },
            Reading::Zones if layer.theme == Theme::Hazard => names(
                format!("Nivel de {}", layer.name.to_lowercase()),
                &[
                    ("#7a3a08", "Amenaza alta", &["3"]),
                    ("#bd6f1f", "Amenaza media", &["2"]),
                    ("#e0a95e", "Amenaza baja", &["1"]),
                    ("#8b9a94", "Área no zonificable", &["13"]),
                ],
            ),
            Reading::Zones if layer.zone_value.is_some() => {
                let labels = wide(layer.breaks, 1_000_000);
                steps(layer, "Millones de pesos por metro cuadrado de suelo, 2026", labels)
            }
            Reading::Zones if layer.zone_category == Some("stratum") => strata(),
            Reading::Zones => names(
                "Uso con más área construida en cada manzana, 2026".into(),
                &[
                    ("#c9d8d0", "Residencial", &["Residencial"]),
                    ("#4a93d0", "Comercio y oficinas", &["Comercio y oficinas"]),
                    ("#66429b", "Dotacional", &["Dotacional"]),
                    ("#a8611a", "Industrial", &["Industrial"]),
                    ("#e0a95e", "Bodegas", &["Bodegas"]),
                    ("#8b9a94", "Depósitos y parqueaderos", &["Depósitos y parqueaderos"]),
                    ("#b9c4bf", "Otros", &["Otros"]),
                ],
            ),
        }
    }

    /// The rule that gives each feature its colour, as the map library reads it.
    pub fn paint(&self, field: &str) -> Value {
        let value = json!(["get", field]);
        if !self.ordered {
            let pairs = self.classes.iter().filter(|class| !class.keys.is_empty());
            let pairs = pairs.flat_map(|class| [json!(class.keys), json!(class.color)]);
            let mut rule = vec![json!("match"), value];
            rule.extend(pairs);
            if rule.len() == 2 {
                return json!(self.classes.first().map_or(BLANK, |class| class.color));
            }
            rule.push(json!(if self.dots { BLANK_POINT } else { BLANK }));
            return Value::Array(rule);
        }
        let mut rule = vec![json!("step"), value.clone(), json!(self.classes[0].color)];
        for class in &self.classes[1..] {
            rule.push(json!(class.keys[0].parse::<f64>().unwrap_or_default()));
            rule.push(json!(class.color));
        }
        json!(["case", ["==", ["typeof", value], "number"], rule, BLANK])
    }

    /// Which features have no value, to cross them with lines.
    pub fn blank(&self, field: &str) -> Option<Value> {
        let (_, codes) = self.missing?;
        Some(json!(["any", ["!", ["has", field]], ["in", ["get", field], ["literal", codes]]]))
    }

    /// Colour of a part of a reading, by its name or by where its range begins.
    pub fn color(&self, key: &str, label: &str) -> Option<&'static str> {
        if self.ordered {
            let value: f64 = key.parse().ok()?;
            let from = |class: &&Class| class.keys[0].parse().is_ok_and(|from: f64| from <= value);
            return self.classes.iter().rfind(from).map(|class| class.color);
        }
        self.classes.iter().find(|class| class.label == label).map(|class| class.color)
    }

    /// The colours with their names. What has no value only appears when there is some.
    pub fn draw(&self, gaps: bool) -> Html {
        let missing = self.missing.filter(|(_, codes)| gaps || !codes.is_empty());
        html! {
            p.strong { (self.title) }
            ul.classes.dots[self.dots] {
                @for class in &self.classes {
                    li { i style=(format!("--c:{}", class.color)) {} (class.label) }
                }
                @if let Some((name, _)) = missing { li.blank { i {} (name) } }
            }
        }
    }
}

fn strata() -> Legend {
    let codes: [&[&str]; 6] = [&["1"], &["2"], &["3"], &["4"], &["5"], &["6"]];
    let labels = ["Estrato 1", "Estrato 2", "Estrato 3", "Estrato 4", "Estrato 5", "Estrato 6"];
    let mut classes: Vec<(&'static str, &str, &[&str])> = STRATA
        .into_iter()
        .zip(labels)
        .zip(codes)
        .map(|((c, label), key)| (c, label, key))
        .collect();
    classes.push((QUIET, "Sin estrato", &["0", "9"]));
    Legend {
        missing: Some(("Sin información", &["7"])),
        ..names("Estrato de cada manzana".into(), &classes)
    }
}
