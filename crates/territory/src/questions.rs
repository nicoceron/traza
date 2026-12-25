//! Published survey figures put together the way a person reads them: one page per question and,
//! for each population, a table with the groups and places that were published side by side.
//! Two populations, two annexes or two periods never share a table.

use std::sync::LazyLock;

use traza_kit::{digest, text::fold};

use crate::{
    brief::care::Annex,
    estimates::{self, Estimate},
    measures::sentence,
};

/// A question, with every table that answers it.
pub struct Question<'a> {
    /// Short name of the question for addresses.
    pub key: String,
    pub family: &'a str,
    pub text: String,
    pub tables: Vec<Table<'a>>,
}

/// What the columns or the rows of a table separate.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Split {
    Nothing,
    Sex,
    Age,
    Place,
}

/// Figures of one population, annex, unit and period.
pub struct Table<'a> {
    pub population: String,
    /// Who is left out of the population, when the annex says so.
    pub note: Option<String>,
    /// Which of the two annexes of the time use survey it comes from.
    pub annex: Option<Annex>,
    pub unit: &'a str,
    pub period: &'a str,
    pub split: Split,
    /// What each row is.
    pub head: &'static str,
    /// The only answer of the table, when its rows are ages or places.
    pub answer: Option<String>,
    pub columns: Vec<String>,
    pub rows: Vec<Line<'a>>,
    /// Whether rows that only say the opposite were left out.
    pub halved: bool,
}

pub struct Line<'a> {
    pub name: String,
    /// One figure per column. `None` when it was not published or not kept.
    pub cells: Vec<Option<&'a Estimate<'a>>>,
}

impl<'a> Question<'a> {
    pub fn figures(&self) -> impl Iterator<Item = &'a Estimate<'a>> + '_ {
        self.tables.iter().flat_map(Table::figures)
    }

    /// The sheet of the annex with most of its figures. Activities that are part of a larger
    /// one share its sheet.
    pub fn sheet(&self) -> &'a str {
        let mut sheets: Vec<(&str, usize)> = Vec::new();
        for figure in self.figures() {
            match sheets.iter_mut().find(|(sheet, _)| *sheet == figure.sheet()) {
                Some((_, count)) => *count += 1,
                None => sheets.push((figure.sheet(), 1)),
            }
        }
        sheets.into_iter().max_by_key(|(_, count)| *count).map_or("", |(sheet, _)| sheet)
    }
}

impl<'a> Table<'a> {
    pub fn figures(&self) -> impl Iterator<Item = &'a Estimate<'a>> + '_ {
        self.rows.iter().flat_map(|line| line.cells.iter().flatten().copied())
    }

    /// People the percentages are computed over, in thousands.
    pub fn base(&self) -> Option<f64> {
        let first = self.rows.first()?.cells.first()?.as_ref()?;
        first.denominator.as_ref()?.published_value
    }
}

/// Every question with published figures.
pub fn all() -> &'static [Question<'static>] {
    static ALL: LazyLock<Vec<Question<'static>>> = LazyLock::new(|| group(estimates::all()));
    &ALL
}

pub fn get(key: &str) -> Option<&'static Question<'static>> {
    all().iter().find(|question| question.key == key)
}

/// What one figure says, apart from its number.
struct Read<'a> {
    row: &'a Estimate<'a>,
    question: String,
    item: Option<String>,
    answer: Option<String>,
    population: String,
    sex: &'static str,
    age: Option<String>,
    place: String,
    /// Whether the figure covers the whole territory of its survey.
    whole: bool,
}

/// Puts figures together by question, in the order they come.
pub fn group<'a>(rows: impl IntoIterator<Item = &'a Estimate<'a>>) -> Vec<Question<'a>> {
    let mut groups: Vec<((&str, String), Vec<Read>)> = Vec::new();
    for row in rows {
        let read = Read::new(row);
        let id = (&*row.family, fold(&read.question));
        // Figures of one question come together, so the last groups are the likely ones.
        match groups.iter_mut().rev().find(|(known, _)| *known == id) {
            Some((_, reads)) => reads.push(read),
            None => groups.push((id, vec![read])),
        }
    }
    let question = |((family, folded), reads): ((&'a str, String), Vec<Read<'a>>)| Question {
        key: digest(&[family, &folded])[..12].to_owned(),
        family,
        text: reads[0].question.clone(),
        tables: tables(&reads),
    };
    groups.into_iter().map(question).collect()
}

/// Separates populations, annexes, units and periods, the largest population first.
fn tables<'a>(reads: &[Read<'a>]) -> Vec<Table<'a>> {
    let id = |read: &Read<'a>| {
        let row = read.row;
        (read.population.clone(), row.geographic_scope.as_deref(), &*row.unit, &*row.period)
    };
    let mut groups: Vec<(_, Vec<&Read<'a>>)> = Vec::new();
    for read in reads {
        let id = id(read);
        match groups.iter_mut().find(|(known, _)| *known == id) {
            Some((_, group)) => group.push(read),
            None => groups.push((id, vec![read])),
        }
    }
    let people = |population: &str| {
        let of = reads.iter().filter(|read| read.population == population);
        let sizes = of.filter_map(|read| read.row.denominator.as_ref()?.published_value);
        sizes.fold(0.0, f64::max)
    };
    groups.sort_by(|a, b| people(&b.0.0).total_cmp(&people(&a.0.0)));
    groups.iter().flat_map(|(_, reads)| split(reads)).collect()
}

/// One population seen by sex, by place and by age, as far as each was published.
fn split<'a>(reads: &[&Read<'a>]) -> Vec<Table<'a>> {
    let names = Names::new(reads);
    let kept: Vec<&Read> = reads.iter().copied().filter(|read| !names.opposite(read)).collect();
    let halved = kept.len() < reads.len();
    let mut answers: Vec<String> = Vec::new();
    for read in &kept {
        push(&mut answers, names.of(read));
    }
    let single = answers.len() == 1;
    let everyone = |read: &Read| read.age.is_none() && read.whole;
    // Whether ages or places were also published for men and for women.
    let crossed = kept.iter().any(|read| read.sex != TOTAL && !everyone(read));
    let by_sex = |read: &Read| read.sex.to_owned();
    let of = |split: Split| -> Vec<&Read<'a>> {
        let picked = kept.iter().filter(|read| {
            let general = read.sex == TOTAL || crossed;
            match split {
                Split::Age => read.whole && (read.age.is_some() || general),
                Split::Place => read.age.is_none() && (!read.whole || general),
                Split::Nothing | Split::Sex => everyone(read),
            }
        });
        picked.copied().collect()
    };
    let make = |split: Split, rows: &dyn Fn(&Read) -> String, columns: &dyn Fn(&Read) -> String| {
        let (columns, rows) = pivot(&of(split), rows, columns);
        let first = kept[0];
        Table {
            population: first.population.clone(),
            note: note(&first.row.population),
            annex: first.row.geographic_scope.as_deref().and_then(Annex::parse),
            unit: &first.row.unit,
            period: &first.row.period,
            split,
            head: "Respuesta",
            answer: None,
            columns,
            rows,
            halved,
        }
    };
    let aged = kept.iter().any(|read| read.age.is_some());
    let placed = kept.iter().any(|read| !read.whole);
    let sexes = kept.iter().any(|read| read.sex != TOTAL);
    let answer = Some(answers[0].clone()).filter(|answer| *answer != TOTAL);
    let mut tables = Vec::new();
    let alone = !aged && !placed;
    if kept.iter().any(|read| everyone(read)) && (alone || sexes && !crossed) {
        let split = if sexes { Split::Sex } else { Split::Nothing };
        tables.push(make(split, &|read| names.of(read), &by_sex));
    }
    let all_ages = if single { "Todas las edades" } else { TOTAL };
    let age = |read: &Read| read.age.clone().unwrap_or_else(|| all_ages.into());
    let place = |read: &Read| read.place.clone();
    for (split, published, head, group) in [
        (Split::Place, placed, "Lugar", &place as &dyn Fn(&Read) -> String),
        (Split::Age, aged, "Edad", &age as &dyn Fn(&Read) -> String),
    ] {
        if published && single {
            tables.push(Table { answer: answer.clone(), head, ..make(split, group, &by_sex) });
        } else if published {
            tables.push(make(split, &|read| names.of(read), group));
        }
    }
    tables
}

const TOTAL: &str = "Total";

/// Places each figure by its row and column. Annexes repeat the total of a population in every
/// table, always with the same value, so the first one stands for all.
fn pivot<'a>(
    reads: &[&Read<'a>],
    row: &dyn Fn(&Read) -> String,
    column: &dyn Fn(&Read) -> String,
) -> (Vec<String>, Vec<Line<'a>>) {
    let mut columns = Vec::new();
    for read in reads {
        push(&mut columns, column(read));
    }
    // Sexes follow the order Total, Hombres, Mujeres, and any total goes first.
    columns.sort_by_key(|name| {
        ["Total", "Hombres", "Mujeres"].iter().position(|n| n == name).unwrap_or(1)
    });
    let mut lines: Vec<Line> = Vec::new();
    for read in reads {
        let name = row(read);
        let line = lines.iter().position(|line| line.name == name).unwrap_or_else(|| {
            lines.push(Line { name, cells: vec![None; columns.len()] });
            lines.len() - 1
        });
        let at = columns.iter().position(|known| *known == column(read)).unwrap_or_default();
        lines[line].cells[at].get_or_insert(read.row);
    }
    (columns, lines)
}

fn push(list: &mut Vec<String>, name: String) {
    if !list.contains(&name) {
        list.push(name);
    }
}

/// How the rows of a population are called. `Libros — Sí` beside `Libros — No` is just
/// `Libros`, because one figure is what the other leaves.
struct Names {
    /// Items answered only with yes or no.
    asked: Vec<Option<String>>,
    items: usize,
}

impl Names {
    fn new(reads: &[&Read]) -> Self {
        let mut items: Vec<Option<String>> = Vec::new();
        for read in reads {
            if !items.contains(&read.item) {
                items.push(read.item.clone());
            }
        }
        let count = items.len();
        items.retain(|item| {
            let mut answers = Vec::new();
            for read in reads.iter().filter(|read| read.item == *item) {
                push(&mut answers, read.answer.clone().unwrap_or_default());
            }
            let no = answers.iter().filter(|answer| negative(answer)).count();
            answers.len() == 2
                && no == 1
                && answers.iter().any(|answer| fold(answer).starts_with("si"))
        });
        Self { asked: items, items: count }
    }

    fn opposite(&self, read: &Read) -> bool {
        self.asked.contains(&read.item) && read.answer.as_deref().is_some_and(negative)
    }

    fn of(&self, read: &Read) -> String {
        match (&read.item, &read.answer) {
            (Some(item), _) if self.asked.contains(&read.item) => item.clone(),
            (Some(item), Some(answer)) if self.items > 1 => {
                format!("{item}, {}", lower(answer))
            }
            (_, Some(answer)) => answer.clone(),
            (item, None) => item.clone().unwrap_or_else(|| TOTAL.into()),
        }
    }
}

fn negative(answer: &str) -> bool {
    let answer = fold(answer);
    answer == "no" || answer == "nunca" || answer.starts_with("no ")
}

impl<'a> Read<'a> {
    fn new(row: &'a Estimate<'a>) -> Self {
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

fn note(population: &str) -> Option<String> {
    let note = population.split(';').find_map(|part| part.trim().strip_prefix("Nota:"))?;
    Some(plain(note))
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

fn lower(text: &str) -> String {
    let mut letters = text.chars();
    letters.next().map(|first| first.to_lowercase().chain(letters).collect()).unwrap_or_default()
}
