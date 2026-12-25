//! What the State publishes as maps: the records of the national geographic catalogue and the
//! services that draw their layers or hand them over.
//!
//! A map says what it shows in its name, so the name is read for its class, place, scale and year.
//! Many services only have a file name (`carto1000jerico05368000`); the ones that follow a pattern
//! are read here and the rest are named by hand in `model/services.txt`.

mod name;
mod way;

use std::{collections::HashMap, sync::LazyLock};

use serde::Deserialize;
use traza_kit::text::fold;
use traza_territory::places::{self, Place};

pub use self::way::{By, Way};
use self::{
    name::{codes, first_year, municipality, place, scale, year},
    way::way,
};
use crate::{
    class::{self, Cover},
    column::Sure,
    model::{Model, Record},
    terms::Terms,
};

/// One layer exactly as its catalogue describes it.
#[derive(Debug, Clone, Deserialize)]
pub struct Layer {
    pub id: String,
    pub from: From,
    pub kind: Form,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub about: String,
    pub publisher: Option<String>,
    #[serde(default)]
    pub themes: Vec<String>,
    #[serde(default)]
    pub places: Vec<String>,
    pub created: Option<String>,
    pub published: Option<String>,
    /// When its description last changed.
    pub meta_at: Option<String>,
    #[serde(default)]
    pub format: Vec<String>,
    pub shape: Option<String>,
    #[serde(default)]
    pub crs: Vec<String>,
    pub frequency: Option<String>,
    /// West, south, east and north.
    #[serde(rename = "box")]
    pub bounds: Option<[f64; 4]>,
    /// Which of the shared texts limit its use.
    #[serde(default)]
    limits: Vec<usize>,
    #[serde(default)]
    pub rights: Vec<String>,
    #[serde(default)]
    pub links: Vec<Link>,
    pub sha: String,
}

/// Protocol, address and name.
#[derive(Debug, Clone, Deserialize)]
pub struct Link(pub Option<String>, pub String, pub Option<String>);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum From {
    /// A description in the national geographic catalogue.
    Record,
    /// A service listed by the national infrastructure of spatial data.
    Service,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Form {
    Dataset,
    Feature,
    Service,
    Model,
    Map,
    Wms,
    Wfs,
    Wmts,
}

impl Form {
    pub fn label(self) -> &'static str {
        match self {
            Self::Dataset => "Conjunto geográfico",
            Self::Feature => "Elemento geográfico",
            Self::Service => "Servicio geográfico",
            Self::Model => "Modelo",
            Self::Map => "Mapa",
            Self::Wms => "Servicio de mapas (WMS)",
            Self::Wfs => "Servicio de datos (WFS)",
            Self::Wmts => "Servicio de teselas (WMTS)",
        }
    }
}

/// A layer as Traza understands it.
#[derive(Debug)]
pub struct Reading {
    pub title: String,
    pub record: Option<&'static Record>,
    pub sure: Sure,
    /// Only a background for other maps, or a test.
    pub background: bool,
    pub place: Option<&'static Place>,
    /// `2000` for a map at 1:2.000.
    pub scale: Option<u32>,
    pub year: Option<i32>,
    pub ways: Vec<Way>,
    pub terms: Terms,
}

impl Layer {
    /// The texts that limit its use, in the words of its owner.
    pub fn limits<'a>(&'a self, texts: &'a [String]) -> impl Iterator<Item = &'a str> {
        self.limits.iter().filter_map(|at| texts.get(*at)).map(String::as_str)
    }
}

pub fn read(model: &'static Model, layer: &Layer, texts: &[String]) -> Reading {
    let mut ways: Vec<Way> = layer.links.iter().filter_map(way).collect();
    ways.sort_by_key(|way| (!way.public, way.by));
    ways.dedup();
    let restricted = layer.rights.iter().any(|right| right == "restricted");
    let terms = match Terms::of_texts(layer.limits(texts)) {
        Terms::Unstated if restricted => Terms::Permission,
        terms => terms,
    };
    let base = Reading {
        title: layer.name.clone(),
        record: None,
        sure: Sure::Literal,
        background: false,
        place: None,
        scale: scale(&layer.name),
        year: year(&layer.name).or_else(|| layer.created.as_deref().and_then(first_year)),
        ways,
        terms,
    };
    match layer.from {
        From::Service => service(model, layer, base),
        From::Record => record(model, layer, base),
    }
}

fn record(model: &'static Model, layer: &Layer, base: Reading) -> Reading {
    let name = subject(&layer.name);
    let cover = Cover {
        id: &layer.id,
        name: &name,
        about: &layer.about,
        publisher: layer.publisher.as_deref().unwrap_or_default(),
        category: "",
        tags: &layer.themes,
    };
    let (mut class, mut sure) = class::classify(model, cover, &[]);
    let mut background = false;
    if sure < Sure::Rule
        && let Some(id) = titled(&layer.name)
    {
        background = id == "-";
        (class, sure) = (model.record(id), Sure::Rule);
    }
    let title = if layer.name.is_empty() {
        "Registro geográfico sin nombre".to_owned()
    } else {
        layer.name.trim_end_matches('.').to_owned()
    };
    let place = place(&layer.name, &layer.places);
    Reading { title, record: class, sure, background, place, ..base }
}

/// The class of a title that the general rules could not settle.
fn titled(name: &str) -> Option<&'static str> {
    static TITLES: LazyLock<Vec<(String, &str)>> = LazyLock::new(|| {
        let lines = include_str!("../model/layers.txt").lines().map(str::trim);
        lines
            .filter(|line| !line.is_empty() && !line.starts_with('#'))
            .map(|line| {
                let (words, class) = line.split_once("=>").expect("words => class");
                (format!(" {} ", words.trim()), class.trim())
            })
            .collect()
    });
    let name = format!(" {} ", traza_kit::text::words(name).join(" "));
    TITLES.iter().find(|(words, _)| name.contains(words.as_str())).map(|(_, class)| *class)
}

/// What a name says without the words that the largest publishers repeat in all of them.
fn subject(name: &str) -> String {
    const STARTS: &[&str] = &["mapa digital", "capa digital", "servicio web geografico"];
    const REPEATED: &[&str] =
        &["sistema de informacion geografic", "sig ", "republica de colombia"];
    let folded = fold(name);
    // Folding a name that keeps its length keeps its places too.
    let same = folded.chars().count() == name.chars().count();
    let start = STARTS.iter().find(|start| folded.starts_with(**start)).map_or(0, |s| s.len());
    let rest: String = if same { name.chars().skip(start).collect() } else { name.to_owned() };
    let parts = rest.split(['.', ',', ';']).map(str::trim).filter(|part| {
        let part = fold(part);
        !part.is_empty() && !REPEATED.iter().any(|repeated| part.starts_with(repeated))
    });
    parts.collect::<Vec<_>>().join(". ")
}

/// What someone wrote about one service.
struct Named {
    title: &'static str,
    class: &'static str,
    place: Option<&'static str>,
    sure: Sure,
}

static SERVICES: LazyLock<HashMap<(&'static str, &'static str), Named>> = LazyLock::new(|| {
    let mut services = HashMap::new();
    let mut group = ("", "", None);
    let lines = include_str!("../model/services.txt").lines().map(str::trim);
    for line in lines.filter(|line| !line.is_empty() && !line.starts_with('#')) {
        if let Some(head) = line.strip_prefix("== ") {
            let mut cells = head.split('|').map(str::trim);
            let mut next = || cells.next().unwrap_or_default();
            let (name, class, place) = (next(), next(), next());
            group = (name, class, (!place.is_empty()).then_some(place));
            continue;
        }
        let mut cells = line.split('|').map(str::trim);
        let mut next = || cells.next().filter(|cell| !cell.is_empty());
        let (name, title) = (next().unwrap_or_default(), next().unwrap_or_default());
        let (class, place) = (next().unwrap_or(group.1), next().or(group.2));
        let (title, sure) = match title.strip_prefix("? ") {
            Some(title) => (title, Sure::Likely),
            None => (title, Sure::Checked),
        };
        services.insert((group.0, name), Named { title, class, place, sure });
    }
    services
});

fn service(model: &'static Model, layer: &Layer, base: Reading) -> Reading {
    let (group, name) = layer.name.split_once(" : ").unwrap_or(("", &layer.name));
    let class = |id: &str| model.record(id);
    let year = year(name);
    if let Some(named) = SERVICES.get(&(group, name)) {
        return Reading {
            title: named.title.to_owned(),
            record: class(named.class),
            sure: named.sure,
            background: named.class == "-",
            place: named.place.and_then(places::get),
            year,
            ..base
        };
    }
    let glued = fold(name);
    if let Some(rest) = glued.strip_prefix("carto") {
        let size: String = rest.chars().take_while(char::is_ascii_digit).collect();
        let scale = size.parse().ok();
        let codes = codes(&rest[size.len()..]);
        if let (Some(size), Some(first)) = (scale, codes.first()) {
            let names: Vec<&str> = codes.iter().map(|place| place.name.as_str()).collect();
            return Reading {
                title: format!("Cartografía básica 1:{} de {}", dotted(size), listed(&names)),
                record: class("cartografia"),
                sure: Sure::Rule,
                place: municipality(first),
                scale,
                year: None,
                ..base
            };
        }
    }
    if let Some(rest) = glued.strip_prefix("potencialuso")
        && let Some(place) = codes(rest).first()
    {
        return Reading {
            title: format!("Potencial de uso del suelo de {}", place.name),
            record: class("suelo"),
            sure: Sure::Rule,
            place: municipality(place),
            year: None,
            ..base
        };
    }
    for (start, title) in [
        ("mapageneraldesuelosdepartamentode", "Suelos de"),
        (
            "mapageneraldecapacidaddeusodelastierrasdepartamentode",
            "Capacidad de uso de las tierras de",
        ),
    ] {
        let department = glued.strip_prefix(start).and_then(|glued| {
            places::departments()
                .find(|place| fold(place.short()).split(' ').collect::<String>().starts_with(glued))
        });
        if let Some(place) = department {
            return Reading {
                title: format!("{title} {}", place.short()),
                record: class("suelo"),
                sure: Sure::Rule,
                place: Some(place),
                year: None,
                ..base
            };
        }
    }
    if let Some((title, id, sure)) = amazon(name) {
        return Reading { title, record: class(id), sure, year, ..base };
    }
    // Some images only say where they are in their address.
    let address = layer.links.first().map(|link| link.1.as_str()).unwrap_or_default();
    if let Some(place) = address
        .split_once("/orto/orto")
        .and_then(|(_, rest)| rest.split('/').next())
        .and_then(|rest| codes(rest).first().copied())
        .filter(|_| !layer.name.contains("Ortoimagen"))
    {
        return Reading {
            title: format!("Ortoimagen de {}", place.full()),
            record: class("imagen_aerea"),
            sure: Sure::Rule,
            place: municipality(place),
            year: None,
            ..base
        };
    }
    let mut read = record(model, layer, base);
    read.year = year;
    read
}

/// `Cob Region 100K 2002`: what the Amazonian institute SINCHI follows, in its own short names.
/// Its published method explains three of them; the others are shown as they are written.
fn amazon(name: &str) -> Option<(String, &'static str, Sure)> {
    let words: Vec<&str> = name.split(' ').collect();
    let [short, area, rest @ ..] = words.as_slice() else { return None };
    let core = area.starts_with("NDFyB");
    if !(core || *area == "Region") {
        return None;
    }
    let (what, class, sure) = match *short {
        "Cob" => ("Cobertura de la tierra", "suelo", Sure::Checked),
        "Eti" => ("Estratos de intervención", "suelo", Sure::Checked),
        "Fag" => ("Paisaje agropecuario", "suelo", Sure::Checked),
        "Eco" => ("Ecosistemas", "area_protegida", Sure::Likely),
        "Puntos" => ("Puntos de verificación", "suelo", Sure::Likely),
        "Ciq" => ("Cicatrices de quema", "suelo", Sure::Likely),
        "Arp" | "Cag" | "TMADB" | "TMAP" | "TMAPB" => ("", "suelo", Sure::Likely),
        _ => return None,
    };
    let what = if what.is_empty() { format!("Capa {short}") } else { what.to_owned() };
    let area_name = if core { "los núcleos forestales de la Amazonia" } else { "la Amazonia" };
    let (mut scale, mut when) = (None, Vec::new());
    for word in area.strip_prefix("NDFyB").into_iter().chain(rest.iter().copied()) {
        let upper = word.to_uppercase();
        if let Some(size) = upper.strip_suffix('K').and_then(|size| size.parse::<u32>().ok()) {
            scale = Some(size * 1000);
        } else if upper.len() >= 4 && upper[..4].bytes().all(|b| b.is_ascii_digit()) {
            when.push(match upper[4..].trim_start_matches('S') {
                "" => upper[..4].to_owned(),
                part => format!("{}-{part}", &upper[..4]),
            });
        } else if matches!(upper.as_str(), "I" | "II" | "III" | "IV")
            && let Some(last) = when.last_mut()
        {
            *last = format!("{last}-{upper}");
        }
    }
    let mut title = format!("{what} de {area_name}");
    if let Some(scale) = scale {
        title = format!("{title}, escala 1:{}", dotted(scale));
    }
    if !when.is_empty() {
        title = format!("{title}, {}", when.join(" a "));
    }
    Some((title, class, sure))
}

fn dotted(number: u32) -> String {
    traza_kit::fmt::int(i64::from(number))
}

/// `Cabrera y Simón Bolívar`.
fn listed(names: &[&str]) -> String {
    match names {
        [] => String::new(),
        [one] => (*one).to_owned(),
        [rest @ .., last] => format!("{} y {last}", rest.join(", ")),
    }
}
