//! Departments, municipalities and populated centers of the DIVIPOLA, by code and by name.
//! Names repeat across departments, so a name alone never decides which place is meant.

use std::{collections::HashMap, sync::LazyLock};

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use traza_kit::{
    Error, Limit, Page, Result, choice, cursor_decode, digest, text::words, unchecked,
};

use crate::data;

pub const SCHEME: &str = "DIVIPOLA";
pub const VERSION: &str = "divipola-observed-2024-12-30";
pub const REVISION: &str = "revision-divipola-source-set-862b30e7b20a8e1be0ce285d";
const PREFIX: &str = "geo-divipola-";

choice! {
    /// Levels of the official division that have a code.
    pub enum Level {
        Department = "department" => "Departamento",
        Municipality = "municipality" => "Municipio",
        Center = "populated_center" => "Centro poblado",
    }
}

#[derive(Debug)]
pub struct Place {
    pub code: &'static str,
    /// As DANE publishes it, in capitals.
    pub official: &'static str,
    /// As people write it.
    pub name: String,
    pub level: Level,
    /// Code and name without accents, capitals or punctuation.
    folded: String,
}

static TEXT: LazyLock<String> = LazyLock::new(|| data::text(data::DIVIPOLA));

/// Every place in order of code, which puts each one right after the place that contains it.
static PLACES: LazyLock<Vec<Place>> = LazyLock::new(|| {
    let rows = TEXT.lines().filter_map(|line| line.split_once('\t'));
    rows.map(|(code, official)| Place {
        code,
        official,
        name: written(official),
        level: match code.len() {
            2 => Level::Department,
            5 => Level::Municipality,
            _ => Level::Center,
        },
        folded: words(&format!("{code} {official}")).join(" "),
    })
    .collect()
});

pub const BOGOTA: &str = "11";

/// Names that public sources use and the official list does not. Each one was checked against
/// the list. `San Pedro` in Antioquia names two places, so it is left out on purpose.
const OTHER_NAMES: [(&str, &str); 32] = [
    ("Distrito Capital de Bogotá", "11"),
    ("Bogotá", "11"),
    ("San Andrés, Providencia y Santa Catalina", "88"),
    ("Bogotá", "11001"),
    ("Bogotá DC", "11001"),
    ("Distrito Capital", "11001"),
    ("Cali", "76001"),
    ("Cartagena", "13001"),
    ("Cúcuta", "54001"),
    ("Santafé de Antioquia", "05042"),
    ("San Vicente", "05674"),
    ("San Andrés", "05647"),
    ("Don Matías", "05237"),
    ("Mompós", "13468"),
    ("Güicán", "15332"),
    ("Piendamó", "19548"),
    ("Sotará", "19760"),
    ("López", "19418"),
    ("Manaure", "20443"),
    ("San Andrés Sotavento", "23670"),
    ("Purísima", "23586"),
    ("San Juan de Río Seco", "25662"),
    ("Belén de Bajirá", "27493"),
    ("Cerro San Antonio", "47161"),
    ("Chibolo", "47170"),
    ("Tumaco", "52835"),
    ("Cuaspud", "52224"),
    ("Tolú Viejo", "70823"),
    ("Sincé", "70742"),
    ("Mariquita", "73443"),
    ("Leguízamo", "86573"),
    ("Barranco Minas", "94343"),
];

/// Departments and municipalities by folded name, official or not.
static BY_NAME: LazyLock<HashMap<String, Vec<&'static Place>>> = LazyLock::new(|| {
    let mut names: HashMap<String, Vec<&'static Place>> = HashMap::new();
    let official = divisions().map(|place| (place.folded_name().to_owned(), place));
    let others =
        OTHER_NAMES.iter().filter_map(|(name, code)| Some((words(name).join(" "), get(code)?)));
    for (name, place) in official.chain(others) {
        let same = names.entry(name).or_default();
        if !same.iter().any(|known| known.code == place.code) {
            same.push(place);
        }
    }
    names
});

impl Place {
    pub fn id(&self) -> String {
        format!("{PREFIX}{}", self.code)
    }

    pub fn href(&self) -> String {
        format!("/markets/{}", self.code)
    }

    /// The department this place belongs to, or itself.
    pub fn department(&self) -> &'static Place {
        get(&self.code[..2]).unwrap_or(&PLACES[0])
    }

    pub fn parent(&self) -> Option<&'static Place> {
        match self.level {
            Level::Department => None,
            Level::Municipality => get(&self.code[..2]),
            Level::Center => get(&self.code[..5]),
        }
    }

    /// Bogotá is a department and its only municipality at once.
    pub fn is_bogota(&self) -> bool {
        self.department().code == BOGOTA
    }

    /// Name that tells this place from the others with the same one: `Buenavista, Córdoba`.
    pub fn full(&self) -> String {
        match self.parent() {
            Some(parent) if parent.name != self.name => format!("{}, {}", self.name, parent.name),
            _ => self.name.clone(),
        }
    }

    /// Name for a legend or a narrow column.
    pub fn short(&self) -> &str {
        if self.code == "88" { "San Andrés y Providencia" } else { &self.name }
    }

    pub fn municipalities(&self) -> impl Iterator<Item = &'static Place> + use<> {
        let code = self.code;
        divisions().filter(move |place| {
            place.level == Level::Municipality && code.len() == 2 && place.code.starts_with(code)
        })
    }

    pub fn unit(&self) -> Unit {
        Unit {
            code: self.code.into(),
            geography_id: self.id(),
            geography_version_id: VERSION.into(),
            level: self.level,
            name: self.official.into(),
            parent_geography_id: self.parent().map(Place::id),
            scheme: SCHEME.into(),
            valid_from: None,
            valid_to: None,
        }
    }

    fn folded_name(&self) -> &str {
        &self.folded[self.code.len() + 1..]
    }
}

/// A place as the published contract and saved evidence describe it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Unit {
    pub code: String,
    pub geography_id: String,
    pub geography_version_id: String,
    pub level: Level,
    pub name: String,
    pub parent_geography_id: Option<String>,
    pub scheme: String,
    pub valid_from: Option<NaiveDate>,
    pub valid_to: Option<NaiveDate>,
}

/// The version of the official list in use.
#[derive(Debug, Clone, Serialize)]
pub struct Version {
    pub boundary_object: Option<()>,
    pub geography_version_id: &'static str,
    pub label: &'static str,
    pub scheme: &'static str,
    pub source_revision_id: &'static str,
    pub status: &'static str,
    pub valid_from: Option<NaiveDate>,
    pub valid_to: Option<NaiveDate>,
}

pub const CURRENT: Version = Version {
    boundary_object: None,
    geography_version_id: VERSION,
    label: "Observed DANE DIVIPOLA source snapshot (departments, municipalities, populated centers)",
    scheme: SCHEME,
    source_revision_id: REVISION,
    status: "current",
    valid_from: None,
    valid_to: None,
};

/// Departments and municipalities.
pub fn divisions() -> impl Iterator<Item = &'static Place> {
    PLACES.iter().filter(|place| place.level != Level::Center)
}

pub fn departments() -> impl Iterator<Item = &'static Place> {
    PLACES.iter().filter(|place| place.level == Level::Department)
}

/// A place by its code: `05`, `05001`, `geo-divipola-05001`, or `5001` when a source dropped
/// the zero at the front.
pub fn get(code: &str) -> Option<&'static Place> {
    let code = code.trim();
    let digits = code.strip_prefix(PREFIX).unwrap_or(code);
    let padded = match digits.len() {
        1 | 4 | 7 => format!("0{digits}"),
        _ => digits.to_owned(),
    };
    let index = PLACES.binary_search_by(|place| place.code.cmp(&padded)).ok()?;
    Some(&PLACES[index])
}

/// The name people use for the place with this code.
pub fn name(code: &str) -> Option<&'static str> {
    get(code).map(|place| place.name.as_str())
}

/// The only department or municipality a published label names, within a department when its
/// code is known. `None` when no place has that name and also when several do.
pub fn named(level: Level, label: &str, department: Option<&str>) -> Option<&'static Place> {
    let same = BY_NAME.get(&words(label).join(" "))?;
    let mut fitting = same.iter().filter(|place| {
        place.level == level && department.is_none_or(|code| place.code.starts_with(code))
    });
    fitting.next().filter(|_| fitting.next().is_none()).copied()
}

/// Departments and municipalities that match what someone typed, best first.
pub fn find(query: &str, limit: usize) -> Vec<&'static Place> {
    let typed = words(query);
    if typed.is_empty() {
        return Vec::new();
    }
    let phrase = typed.join(" ");
    let named = BY_NAME.get(&phrase);
    let rank = |place: &'static Place| {
        if get(query).is_some_and(|exact| exact.code == place.code) {
            return Some(0);
        }
        if named.is_some_and(|same| same.iter().any(|named| named.code == place.code)) {
            return Some(1);
        }
        if place.folded_name().starts_with(&phrase) {
            return Some(2);
        }
        let around = place.department().folded_name();
        let within = |text: &str, word: &str| text.split(' ').any(|part| part.starts_with(word));
        let every = typed.iter().all(|w| within(place.folded_name(), w) || within(around, w));
        let own = typed.iter().any(|word| within(place.folded_name(), word));
        (every && own).then_some(3)
    };
    let mut found: Vec<_> =
        divisions().filter_map(|place| rank(place).map(|rank| (rank, place))).collect();
    found.sort_by_key(|(rank, place)| (*rank, place.level, place.folded_name(), place.code));
    found.into_iter().take(limit).map(|(_, place)| place).collect()
}

/// What `geographies.search` accepts.
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Search {
    query: Option<String>,
    #[serde(default)]
    schemes: Vec<String>,
    #[serde(default)]
    levels: Vec<String>,
    parent_geography_id: Option<String>,
    reference_date: Option<NaiveDate>,
    #[serde(default, skip_serializing)]
    limit: Limit<50, 100>,
    #[serde(skip_serializing)]
    cursor: Option<String>,
}
unchecked!(Search);

/// Places whose code and name contain the text, in order of code.
pub fn search(request: &Search) -> Result<Page<Unit>> {
    let scope = format!("geographies:{}", digest(request));
    let after = cursor_decode(request.cursor.as_deref(), &scope).map_err(|error| {
        if error.is("CURSOR_SCOPE_MISMATCH") {
            Error::invalid(
                "GEOGRAPHY_CURSOR_QUERY_MISMATCH",
                "Esa página pertenece a otra búsqueda de lugares.",
            )
        } else {
            Error::invalid("GEOGRAPHY_CURSOR_INVALID", "La página solicitada no es válida.")
        }
    })?;
    let after = after.and_then(|position| position.into_iter().next());
    let typed = words(request.query.as_deref().unwrap_or_default()).join(" ");
    let rows = PLACES
        .iter()
        .filter(|place| {
            (request.schemes.is_empty() || request.schemes.iter().any(|scheme| scheme == SCHEME))
                && (request.levels.is_empty()
                    || request.levels.iter().any(|level| level == place.level.as_str()))
                && request
                    .parent_geography_id
                    .as_ref()
                    .is_none_or(|id| place.parent().is_some_and(|parent| parent.id() == *id))
                && place.folded.contains(&typed)
                && after.as_deref().is_none_or(|after| place.code > after)
        })
        .take(*request.limit + 1)
        .map(Place::unit)
        .collect();
    Ok(Page::from_rows(rows, *request.limit, &scope, |unit| vec![unit.code.clone()]))
}

/// Official capitals as people write them: `VALLE DEL CAUCA` becomes `Valle del Cauca`.
fn written(official: &str) -> String {
    const JOINERS: [&str; 7] = ["DE", "DEL", "LA", "LAS", "LOS", "EL", "Y"];
    let word = |(index, word): (usize, &str)| {
        if word == "D.C." {
            return word.to_owned();
        }
        if index > 0 && JOINERS.contains(&word) {
            return word.to_lowercase();
        }
        let mut started = false;
        let letters = word.chars().flat_map(|letter| {
            let capital = !started && letter.is_alphabetic();
            started |= capital;
            if capital { vec![letter] } else { letter.to_lowercase().collect() }
        });
        letters.collect()
    };
    official.split(' ').enumerate().map(word).collect::<Vec<_>>().join(" ")
}
