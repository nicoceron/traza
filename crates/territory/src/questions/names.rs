//! Names of questions, answers, people and places of the annexes in the words of a person.

use traza_kit::text::fold;

use crate::{estimates::Estimate, measures::sentence};

pub const TOTAL: &str = "Total";

/// What one figure says, apart from its number.
pub struct Read<'a> {
    pub row: &'a Estimate<'a>,
    pub question: String,
    pub item: Option<String>,
    pub answer: Option<String>,
    pub population: String,
    pub sex: &'static str,
    pub age: Option<String>,
    pub place: String,
    /// Whether the figure covers the whole territory of its survey.
    pub whole: bool,
}

impl<'a> Read<'a> {
    pub fn new(row: &'a Estimate<'a>) -> Self {
        let (question, item, answer) = words(row);
        let cohort = |name: &str| row.cohort.as_ref()?.get(name)?.as_str();
        let sex = match cohort("sex") {
            Some("Hombre" | "Hombres") => "Hombres",
            Some("Mujer" | "Mujeres") => "Mujeres",
            _ => TOTAL,
        };
        let level = &*row.geography.level;
        let label = &*row.geography.label;
        Self {
            row,
            question,
            item,
            answer,
            population: population(&row.population),
            sex,
            age: cohort("age").map(age),
            place: place(label),
            whole: matches!(level, "national" | "survey_domain") || label.starts_with("Colombia"),
        }
    }
}

/// The question of a figure, the thing it asks about and the answer it counts.
fn words(row: &Estimate) -> (String, Option<String>, Option<String>) {
    let label = &*row.label;
    match &*row.family {
        "ENUT" => (activity(row.question()), None, None),
        "ENTIC Hogares" => {
            ("Para qué usan la inteligencia artificial".into(), None, Some(plain(label)))
        }
        "ECC" | "ENLEC" => {
            let asked = plain(row.question().split(" — ").next().unwrap_or_default());
            let Some((item, answer)) = label.rsplit_once(" — ").filter(|_| label != row.question())
            else {
                return (asked, None, None);
            };
            let item = Some(plain(item)).filter(|item| fold(item) != fold(&asked));
            (renamed(&asked), item, Some(plain(answer)))
        }
        _ => {
            let label = plain(label);
            let (question, answer) = label.split_once(": ").unwrap_or((&label, ""));
            let answer = answer.trim_start_matches(|c: char| c.is_ascii_digit()).trim();
            let answer = match answer {
                "" => None,
                "Total nacional" | "Total 24 ciudades y áreas metropolitanas" => {
                    Some("Gasto total".to_owned())
                }
                answer => Some(answer.to_owned()),
            };
            (renamed(question), None, answer)
        }
    }
}

/// Two annexes of a survey name the same question differently, and some names are for
/// statisticians.
fn renamed(question: &str) -> String {
    match question {
        "Eventos, presentaciones y espectáculos culturales" => {
            "Asistencia a eventos, presentaciones y espectáculos culturales"
        }
        "Espacios culturales" => "Asistencia a espacios culturales",
        // The same sheet repeats the question for towns and countryside under another heading.
        "Frecuencia de escritura" => "Qué escribe",
        // The DANE published only a part of what these questions asked.
        "Frecuencia de lectura de libros y revistas" => "Frecuencia de lectura de revistas",
        "Frecuencia en el consumo de televisión, señal de radio y música grabada" => {
            "Frecuencia en el consumo de radio y música grabada"
        }
        "Frecuencia en el consumo de videos y videojuegos" => {
            "Frecuencia en el consumo de videojuegos"
        }
        "Uso de Internet" => "Uso de internet",
        "Gasto promedio mensual por hogar adquirente" => "Gasto de los hogares al mes",
        "Gasto promedio per cápita día" => "Gasto de quienes viajan al día",
        "Personas que realizaron turismo interno y/o excursionismo interno" => {
            "Personas que viajaron dentro del país"
        }
        "Personal ocupado" => "Personas que trabajan en micronegocios",
        "Ventas o ingresos (Miles de pesos)" => "Ventas de los micronegocios en el año",
        "Valor agregado (Miles de pesos)" => "Valor agregado de los micronegocios en el año",
        "Micronegocios por situación del propietario" => {
            "Micronegocios con empleados y por cuenta propia"
        }
        other => other,
    }
    .into()
}

/// `Participación en actividades de limpieza` and `Tiempo promedio por participante en
/// actividades de limpieza` are two figures of the same activity.
fn activity(question: &str) -> String {
    const ENDS: [&str; 2] = ["(participación) (%)", "(tiempo por participante) (hh:mm)"];
    const STARTS: [&str; 3] = [
        "Participación en ",
        "Tiempo promedio por participante en ",
        "Tiempo por participante en ",
    ];
    // The annex writes one of them with a typing error.
    const FILLERS: [&str; 3] = ["actividades en ", "actividades de ", "actidades de "];
    let mut text = question;
    for end in ENDS {
        text = text.strip_suffix(end).unwrap_or(text).trim_end();
    }
    if let Some(rest) = STARTS.iter().find_map(|start| text.strip_prefix(start)) {
        text = rest;
        while let Some(rest) = FILLERS.iter().find_map(|filler| text.strip_prefix(filler)) {
            text = rest;
        }
    }
    named(&plain(text)).into()
}

/// Activities of the time use survey whose name only makes sense to a statistician, or that are
/// written in two ways.
fn named(activity: &str) -> &str {
    match activity {
        "Trabajo remunerado y sus actividades conexas" => {
            "Trabajo remunerado, con traslados y búsqueda de empleo"
        }
        "Trabajo remunerado (excepto producción de bienes para uso final propio)" => {
            "Trabajo remunerado"
        }
        "Trabajo en producción de bienes para uso final propio de los hogares" => {
            "Producir bienes para el propio hogar"
        }
        "Conexas a las actividades de trabajo remunerado"
        | "Actividades conexas a las actividades de trabajo remunerado" => {
            "Traslados al trabajo y búsqueda de empleo"
        }
        "Trabajo no remunerado y sus actividades conexas" => "Trabajo no remunerado, con traslados",
        "Actividades conexas al trabajo no remunerado" => {
            "Traslados y otras tareas del trabajo no remunerado"
        }
        "Actividades de trabajo no remunerado no clasificadas" => "Otro trabajo no remunerado",
        "Traslados relacionados con el trabajo no remunerado" => {
            "Traslados por el trabajo no remunerado"
        }
        "Carga global (total) de trabajo" => "Trabajo pago y no pago en total",
        "Suministro de alimentos para el hogar" => {
            "Comida del hogar, de cocinar a lavar los platos"
        }
        "Preparar y/o servir alimentos para el hogar" => "Preparar o servir la comida",
        "Levantar platos, lavar la loza" | "Levantar platos, lavar loza" => "Lavar los platos",
        "Mantenimiento de vestuario para el hogar" => "Ropa del hogar, de lavarla a repararla",
        "Limpieza y mantenimiento para el hogar" => "Limpieza y mantenimiento del hogar",
        "Compras y administración del hogar (no incluye traslados)" => {
            "Compras y administración del hogar, sin traslados"
        }
        "Cuidado a menores de 5 años pertenecientes al hogar" => {
            "Cuidado de menores de 5 años del hogar"
        }
        "Jugar con menores de 5 años pertenecientes al hogar" => {
            "Jugar con menores de 5 años del hogar"
        }
        "Suministrar medicamentos, terapias o rehabilitaciones"
        | "Suministrar medicamentos, terapias o rehabilitación" => {
            "Dar medicamentos, terapias o rehabilitación"
        }
        "Apoyo no remunerado a personas del hogar" => "Apoyo a personas del hogar",
        "Actividades de voluntariado" => "Voluntariado",
        "Actividades de cuidado personal" => "Cuidado personal, dormir y comer",
        "Actividades conexas a las actividades personales" => {
            "Traslados de las actividades personales"
        }
        other => other,
    }
}

/// Whom the figures describe, without the group or place each one adds.
fn population(text: &str) -> String {
    let base = plain(text.split(';').next().unwrap_or_default());
    let known = match base.as_str() {
        "Hogares que adquieren el bien o servicio de la división CCIF indicada" => {
            "Hogares que compran en cada categoría"
        }
        "Hogares del municipio y área explícitos" => "Hogares de cada lugar",
        "Hogares en viviendas distintas de tradicional indígena" => {
            "Hogares, sin contar las viviendas indígenas tradicionales"
        }
        "Micronegocios en el dominio publicado" | "Micronegocios del dominio publicado" => {
            "Micronegocios, de hasta nueve personas"
        }
        _ => "",
    };
    if !known.is_empty() {
        return known.into();
    }
    let people = base.strip_prefix("Total de ").or_else(|| base.strip_prefix("Total "));
    // `personas 12 años` and `personas de 12 años` are the same people.
    let people = capital(people.unwrap_or(&base))
        .replacen("Personas 5 a", "Personas de 5 a", 1)
        .replacen("Personas 12 a", "Personas de 12 a", 1);
    people.trim_end_matches('.').to_owned()
}

pub fn note(population: &str) -> Option<String> {
    let note = population.split(';').find_map(|part| part.trim().strip_prefix("Nota:"))?;
    Some(plain(note).trim_end_matches('.').to_owned())
}

fn age(text: &str) -> String {
    let text = text.strip_prefix("De ").unwrap_or(text);
    if text.contains("años") {
        return text.into();
    }
    match text.split_once(" y más") {
        Some((from, _)) => format!("{from} años y más"),
        None => format!("{text} años"),
    }
}

/// The part of the country a figure describes, in the words the rest of the pages use.
pub fn place(label: &str) -> String {
    let (town, area) = label.split_once(" — ").unwrap_or((label, ""));
    match (town, fold(area).as_str()) {
        (town, "cabecera") => return format!("{town}, zona urbana"),
        (town, "centro poblado y rural disperso") => return format!("{town}, zona rural"),
        (town, "total") => return town.into(),
        _ => {}
    }
    match fold(label).as_str() {
        "total nacional" => "Todo el país".into(),
        "colombia, cabeceras municipales" => "Zona urbana del país".into(),
        "cabeceras municipales" | "cabeceras" | "cabecera" => "Cabeceras municipales".into(),
        "centros poblados y rural disperso" => "Centros poblados y zona rural".into(),
        "bogota localidad urbana" => "Bogotá, zona urbana".into(),
        other if other.contains("24 ciudades") => "24 ciudades y sus alrededores".into(),
        _ => label.into(),
    }
}

/// A label of an annex as a person would write it: on one line, without marks of footnotes and
/// without shouting.
fn plain(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut letters = text.chars().filter(|c| *c != '*').peekable();
    let mut before = ' ';
    while let Some(letter) = letters.next() {
        let note = letter.is_ascii_digit()
            && before.is_alphabetic()
            && letters.peek().is_none_or(|next| !next.is_alphanumeric());
        let blank = letter.is_whitespace();
        if !(note || blank && before == ' ') {
            before = if blank { ' ' } else { letter };
            out.push(before);
        }
    }
    let text = out.trim();
    if text.chars().any(char::is_lowercase) { capital(text) } else { sentence(text) }
}

fn capital(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}

pub fn lower(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_lowercase().chain(letters).collect()).unwrap_or_default()
}

/// Whether an answer only says yes, such as `Sí` or `Sí leyó`.
pub fn positive(answer: &str) -> bool {
    let answer = fold(answer);
    answer == "si" || answer.starts_with("si ")
}

/// Whether an answer only says what the others leave.
pub fn negative(answer: &str) -> bool {
    let answer = fold(answer);
    answer == "no" || answer == "nunca" || answer.starts_with("no ")
}
