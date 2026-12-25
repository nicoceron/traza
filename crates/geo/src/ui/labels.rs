//! What each figure is called on screen. The API and the cases keep the names that the layers
//! give to their figures, and here those names become the words a person would use.

use super::words;
use crate::{layers::Layer, names::readable, selection::Distribution};

/// A figure of a layer, by its name in the reading.
pub fn total<'a>(layer: Option<&Layer>, name: &str, label: &'a str) -> &'a str {
    let hazard = layer.is_some_and(Layer::is_hazard);
    match (name, label) {
        ("zones", "UPZ completas") => "Zonas completas",
        ("zones", _) if hazard => "Áreas marcadas",
        ("zones", _) => "Manzanas",
        ("coverage", _) if hazard => "Parte del círculo con áreas marcadas",
        ("coverage", _) => "Parte del círculo con manzanas",
        ("persons", "Población proyectada 2026 de UPZ completas") => {
            "Personas proyectadas para 2026"
        }
        ("men", _) => "Hombres",
        ("women", _) => "Mujeres",
        ("density", _) => "Densidad en las manzanas",
        ("median_floors", _) => "Mediana de pisos",
        ("value_mean", _) => "Valor promedio del suelo",
        _ => label,
    }
}

/// The title of a distribution.
pub fn title(distribution: &Distribution) -> String {
    let known = match distribution.name.as_str() {
        "sex" => "Personas por sexo",
        "age" => "Personas por edad",
        "crash_class" => "Por clase de siniestro",
        "hour" => "Por hora del día",
        "year" => "Por año",
        "area_by_value" => "Área por valor del suelo",
        "subgroup" => "Por tipo de sitio",
        name if name.starts_with("exposure_") => {
            return distribution.label.replacen("Personas (2018) por", "Personas según la", 1);
        }
        _ => return distribution.label.clone(),
    };
    known.into()
}

/// What is counted. The layers use the words of somebody who draws maps.
pub fn unit<'a>(layer: Option<&Layer>, unit: &'a str) -> &'a str {
    match unit {
        "registros" => "bloques",
        "polígonos" if layer.is_some_and(Layer::is_hazard) => "áreas",
        "polígonos" => "manzanas",
        "UPZ" => "zonas",
        _ => unit,
    }
}

/// What a distribution counts or measures, as the heading of its column.
pub fn amounts(distribution: &Distribution) -> String {
    match distribution.unit.as_deref() {
        Some("ha") => "Área".into(),
        Some(counted) => words::capital(unit(None, counted)),
        None => "Valor".into(),
    }
}

/// What the parts of a distribution are, as the heading of their column.
pub fn parts(distribution: &Distribution) -> &'static str {
    match distribution.name.as_str() {
        "sex" => "Sexo",
        "age" => "Edad",
        "education" => "Nivel",
        "dwelling_type" => "Vivienda",
        "occupancy" => "Ocupación",
        "stratum" => "Estrato",
        "services" => "Servicio",
        "floors" => "Pisos",
        "basements" => "Sótanos",
        "cantilever" => "En voladizo",
        "improvement" => "En predio ajeno",
        "hour" => "Hora",
        "weekday" => "Día",
        "year" => "Año",
        "severity" => "Gravedad",
        "crash_class" => "Clase",
        "locality" => "Localidad",
        "group" => "Grupo",
        "subgroup" => "Tipo",
        "area_by_value" => "Valor",
        "area_by_category" => match distribution.label.as_str() {
            "Área por uso predominante" => "Uso",
            "Área por estrato" => "Estrato",
            _ => "Nivel",
        },
        name if name.starts_with("exposure_") => "Nivel",
        _ => "Parte",
    }
}

/// `0-9` is `0 a 9 años`, and `80+` is `80 años o más`.
fn range(text: &str, one: &str, many: &str) -> String {
    match (text.split_once('-'), text.strip_suffix('+')) {
        (Some((from, to)), _) => format!("{from} a {to} {many}"),
        (None, Some(from)) => format!("{from} {many} o más"),
        (None, None) if text == "1" => format!("1 {one}"),
        (None, None) => format!("{text} {many}"),
    }
}

/// A part as short as the axis of a chart needs it.
pub fn tick(distribution: &str, label: &str) -> String {
    match label.parse::<u32>() {
        Ok(hour) if distribution == "hour" => format!("{hour} h"),
        _ => label.to_owned(),
    }
}

/// One part of a distribution.
pub fn part(distribution: &str, label: &str) -> String {
    match distribution {
        "age" => {
            let years = label.trim_start_matches("Personas de ").trim_end_matches(" años");
            range(years, "año", "años")
        }
        "floors" => range(label, "piso", "pisos"),
        "hour" => format!("{label}:00 a {label}:59"),
        "basements" if label.starts_with("0 ") => "Sin sótano".into(),
        _ => readable(label),
    }
}

/// What to know before reading a distribution.
pub fn note(distribution: &Distribution) -> Option<String> {
    if let Some(why) = distribution.unread() {
        return Some(format!("No se pudo leer esta amenaza. {}", words::capital(why)));
    }
    let note = distribution.note.as_deref()?;
    Some(match (distribution.name.as_str(), note) {
        // The old application wrote the code of an edition here.
        (name, _) if name.starts_with("exposure_") => {
            "Cada manzana cuenta en la zona más severa que contiene su punto interior.".to_owned()
        }
        ("services", _) => {
            "Cada dato es un conteo aparte. No son las partes de un total.".to_owned()
        }
        (_, "UPZ completas seleccionadas.") => {
            "Suma las zonas completas que tienen su centro en el círculo.".to_owned()
        }
        (_, note) => match note.split_once(" UPZ de la Cabecera Municipal") {
            Some((count, _)) => format!("Suma las {count} zonas de la cabecera municipal."),
            None => note.to_owned(),
        },
    })
}
