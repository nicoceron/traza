//! Where each page and each file of a copy goes, with the names that people gave them.

use std::collections::{HashMap, HashSet};

use traza_web::Keepsake;
use url::Url;

/// The folder of everything that has an address in Traza.
const ROOT: &str = "contenido";
/// Longest name of a file or folder. Windows opens nothing whose whole path is too long.
const LONGEST: usize = 56;

/// Parameters that make another page of the same path: a later part of a list, an earlier run or
/// another version. The others only change how it looks.
const TURNS: [&str; 4] = ["cursor", "pagina", "run", "version"];

/// An address of Traza without what only changes how its page looks.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct Address {
    pub path: String,
    /// The parameters that matter, in the order of [`TURNS`].
    turns: Vec<(&'static str, String)>,
}

/// Where a link of a page leads.
pub enum Leads {
    Inside(Inside),
    /// Another place of the same page.
    Here,
    Outside,
}

/// Somewhere in Traza.
pub struct Inside {
    pub to: Address,
    /// The place in that page.
    pub part: Option<String>,
    /// Whether it says more than which page, such as what to start there.
    pub more: bool,
}

impl Address {
    pub fn new(path: impl Into<String>) -> Self {
        Self { path: path.into(), turns: Vec::new() }
    }

    /// The address as Traza is asked for it. `whole` is the query that shows everything.
    pub fn asked(&self, whole: &str) -> String {
        let mut query = whole.to_owned();
        if !self.turns.is_empty() {
            let mark = query.len();
            let mut written = url::form_urlencoded::Serializer::for_suffix(query, mark);
            written.extend_pairs(&self.turns);
            query = written.finish();
        }
        if query.is_empty() { self.path.clone() } else { format!("{}?{query}", self.path) }
    }

    /// Reads a link of the page at this address. `origin` is where Traza answers.
    pub fn leads(&self, href: &str, origin: &Url) -> Leads {
        if href.starts_with('#') {
            return Leads::Here;
        }
        let mut here = origin.clone();
        here.set_path(&self.path);
        let Ok(url) = here.join(href) else { return Leads::Outside };
        if url.origin() != origin.origin() {
            return Leads::Outside;
        }
        let turn = |name: &&'static str| {
            let (_, value) = url.query_pairs().find(|(key, _)| key == *name)?;
            let first = value.is_empty() || (*name == "pagina" && value == "1");
            (!first).then(|| (*name, value.into_owned()))
        };
        let turns = TURNS.iter().filter_map(turn).collect();
        let path = url.path().trim_end_matches('/');
        let path = if path.is_empty() { "/" } else { path };
        Leads::Inside(Inside {
            to: Self { path: path.into(), turns },
            part: url.fragment().map(str::to_owned),
            more: url.query_pairs().any(|(key, _)| !TURNS.contains(&&*key)),
        })
    }
}

/// Every place given so far. Two things never share one, not even where capitals don't count.
pub struct Shelf {
    names: HashMap<String, Keepsake>,
    /// Place of the page at each path, without its ending. Its folder has the same name.
    stems: HashMap<String, String>,
    pages: HashMap<Address, String>,
    parts: HashMap<String, usize>,
    taken: HashSet<String>,
}

impl Shelf {
    pub fn new(names: impl IntoIterator<Item = Keepsake>) -> Self {
        let names = names.into_iter().map(|kept| (kept.address.clone(), kept)).collect();
        Self {
            names,
            stems: HashMap::new(),
            pages: HashMap::new(),
            parts: HashMap::new(),
            taken: HashSet::new(),
        }
    }

    /// Whether it was announced as a file, and not as a page.
    pub fn is_file(&self, address: &Address) -> bool {
        self.names.get(&address.path).is_some_and(|kept| kept.file)
    }

    /// Where the page or the file at an address goes. It is always the same place.
    pub fn place(&mut self, address: &Address) -> String {
        if let Some(place) = self.pages.get(address) {
            return place.clone();
        }
        let place = if let Some(file) = self.names.get(&address.path).filter(|kept| kept.file) {
            let name = clean_file(&file.name);
            // Beside the page about it: `…/documentos/RUT.html` and `…/documentos/RUT.pdf`.
            let mut about = address.path.as_str();
            while let Some((above, _)) = about.rsplit_once('/') {
                about = above;
                if self.names.get(about).is_some_and(|kept| !kept.file) {
                    break;
                }
            }
            let folder = about.rsplit_once('/').map_or("", |(above, _)| above).to_owned();
            let folder = self.stem(&folder);
            let (base, ending) = name.rsplit_once('.').unwrap_or((&name, ""));
            let dot = if ending.is_empty() { "" } else { "." };
            self.free(&folder, base, &format!("{dot}{ending}"))
        } else {
            let stem = self.stem(&address.path);
            match address.turns.last() {
                None => format!("{stem}.html"),
                Some((what, value)) => {
                    let turn = match *what {
                        "version" => format!("versión {value}"),
                        "run" => "consulta anterior".into(),
                        _ => {
                            let part = self.parts.entry(stem.clone()).or_insert(1);
                            *part += 1;
                            format!("parte {part}")
                        }
                    };
                    let (folder, name) = stem.rsplit_once('/').unwrap_or(("", &stem));
                    self.free(folder, &format!("{name}, {}", clean(&turn)), ".html")
                }
            }
        };
        self.pages.insert(address.clone(), place.clone());
        place
    }

    /// Place of the page at a path without its ending, which is also the folder of what is
    /// under it.
    fn stem(&mut self, path: &str) -> String {
        if let Some(stem) = self.stems.get(path) {
            return stem.clone();
        }
        let Some((above, last)) = path.rsplit_once('/').filter(|(_, last)| !last.is_empty()) else {
            return ROOT.into();
        };
        let name = match self.names.get(path) {
            Some(kept) => clean(&kept.name),
            None => clean(word(last)),
        };
        let folder = self.stem(above);
        let place = self.free(&folder, &name, ".html");
        let stem = place.trim_end_matches(".html").to_owned();
        self.stems.insert(path.into(), stem.clone());
        stem
    }

    /// A place of a folder that nothing has, with a number when the name is already used.
    fn free(&mut self, folder: &str, name: &str, ending: &str) -> String {
        let mut place = format!("{folder}/{name}{ending}");
        let mut number = 1;
        while !self.taken.insert(place.to_lowercase()) {
            number += 1;
            place = format!("{folder}/{name} ({number}){ending}");
        }
        place
    }
}

/// How people call the parts of Traza, where their address says it otherwise.
fn word(part: &str) -> &str {
    match part {
        "cases" => "casos",
        "opportunity" => "oportunidad",
        "shortlist" => "proveedores",
        "decision" => "decisión",
        "duenos" => "dueños",
        "work" => "seguimiento",
        "seguimientos" => "empresas vigiladas",
        "siguiendo" => "lo que sigue el equipo",
        "lotes" => "revisiones",
        "changes" => "cambios",
        "investigations" => "investigaciones",
        "consulta" => "consultas",
        "lists" => "listas propias",
        "policies" => "políticas de verificación",
        "kyb-templates" => "formularios",
        "identity" => "registros parecidos",
        "team" => "equipo",
        _ => part,
    }
}

/// A name that any computer accepts for a file or a folder.
fn clean(name: &str) -> String {
    let allowed = |c: char| match c {
        '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*' => ' ',
        c if c.is_control() => ' ',
        c => c,
    };
    let name: String = name.chars().map(allowed).collect();
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    let name = short(&name).trim_matches(['.', ' ']);
    if name.is_empty() {
        return "sin nombre".into();
    }
    if reserved(name) { format!("_{name}") } else { name.into() }
}

/// The words that fit in a name, whole unless the first ones are too long.
fn short(name: &str) -> &str {
    let Some((end, _)) = name.char_indices().nth(LONGEST) else { return name };
    let word = name[..end].rfind(' ').filter(|at| *at > end / 2);
    name[..word.unwrap_or(end)].trim_end_matches([',', ';', '-', '(', ' '])
}

/// The same for a file, which keeps its ending.
fn clean_file(name: &str) -> String {
    match name.rsplit_once('.') {
        Some((base, ending))
            if (1..=8).contains(&ending.len())
                && ending.bytes().all(|byte| byte.is_ascii_alphanumeric()) =>
        {
            format!("{}.{}", clean(base), ending.to_lowercase())
        }
        _ => clean(name),
    }
}

/// Names that Windows keeps for itself.
fn reserved(name: &str) -> bool {
    let base = name.split('.').next().unwrap_or(name).trim().to_uppercase();
    let port = base.strip_prefix("COM").or_else(|| base.strip_prefix("LPT"));
    matches!(base.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || port.is_some_and(|number| number.len() == 1 && number != "0")
}

/// The link from one place of the copy to another.
pub fn between(from: &str, to: &str) -> String {
    let from: Vec<&str> = from.split('/').collect();
    let to: Vec<&str> = to.split('/').collect();
    let folders = from.len() - 1;
    let shared = from[..folders].iter().zip(&to[..to.len() - 1]).take_while(|(a, b)| a == b);
    let shared = shared.count();
    let mut link = "../".repeat(folders - shared);
    for (at, part) in to[shared..].iter().enumerate() {
        if at > 0 {
            link.push('/');
        }
        written(part, &mut link);
    }
    link
}

/// Writes a name so that it works in a link, whatever characters it has.
fn written(name: &str, link: &mut String) {
    for byte in name.bytes() {
        if byte.is_ascii_alphanumeric() || matches!(byte, b'-' | b'.' | b'_' | b'~') {
            link.push(char::from(byte));
        } else {
            link.push_str(&format!("%{byte:02X}"));
        }
    }
}
