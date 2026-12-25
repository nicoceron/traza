//! The consolidated list of the United Nations Security Council, in XML.

use std::collections::HashSet;

use roxmltree::{Document, Node};
use traza_kit::{Error, Result};

use super::entry::{Entry, Trust, Who};

pub const FILE: &str = "https://scsanctions.un.org/resources/xml/en/consolidated.xml";
/// The address above answers with a redirection to the second host.
pub const HOSTS: [&str; 2] = ["scsanctions.un.org", "unsolprodfiles.blob.core.windows.net"];

const RECORDS: usize = 100_000;

/// What the list says, and how many records it has that could not be understood.
pub struct Publication {
    pub entries: Vec<Entry>,
    pub left_out: usize,
    /// When the list was generated, as it writes it.
    pub generated: Option<String>,
}

fn changed(what: &str) -> Error {
    tracing::warn!(what, "the UN publication has another shape");
    Error::unavailable("UN_FORMAT_INVALID", "La lista cambió de formato y Traza no la puede leer.")
}

pub fn read(body: &[u8]) -> Result<Publication> {
    let text = std::str::from_utf8(body).map_err(|_| changed("encoding"))?;
    // A document type declaration is refused here, which also covers a web page in its place.
    let document = Document::parse(text).map_err(|_| changed("document"))?;
    let root = document.root_element();
    if root.tag_name().name() != "CONSOLIDATED_LIST" {
        return Err(changed("root"));
    }
    let mut entries = Vec::new();
    let mut left_out = 0;
    let mut seen = HashSet::new();
    for (section, item, who) in
        [("ENTITIES", "ENTITY", Who::Company), ("INDIVIDUALS", "INDIVIDUAL", Who::Person)]
    {
        for node in children(root, section).flat_map(|section| children(section, item)) {
            match record(node, who) {
                Some(found) if !seen.insert(found[0].record.clone()) => {
                    return Err(changed("repeated record"));
                }
                Some(found) => entries.extend(found),
                None => left_out += 1,
            }
        }
    }
    if entries.len() > RECORDS {
        return Err(Error::unavailable("UN_RESPONSE_TOO_LARGE", "La lista es demasiado grande."));
    }
    if !entries.iter().any(|entry| entry.who == Some(Who::Company)) {
        return Err(Error::unavailable(
            "UN_EMPTY_PUBLICATION",
            "La fuente entregó una lista vacía.",
        ));
    }
    let generated = root.attribute("dateGenerated").map(str::trim).filter(|text| !text.is_empty());
    Ok(Publication { entries, left_out, generated: generated.map(str::to_owned) })
}

fn children<'a, 'i>(
    node: Node<'a, 'i>,
    name: &'static str,
) -> impl Iterator<Item = Node<'a, 'i>> + use<'a, 'i> {
    node.children().filter(move |child| child.tag_name().name() == name)
}

/// Text of the only child with a name. The list writes `na` when there is nothing.
fn text<'a>(node: Node<'a, '_>, name: &'static str) -> Option<&'a str> {
    let mut found = children(node, name);
    let value = found.next()?.text()?.trim();
    let single = found.next().is_none();
    (single && !value.is_empty() && !value.eq_ignore_ascii_case("na") && value.len() <= 20_000)
        .then_some(value)
}

/// Every name of a record, the main one first. `None` when it lacks what identifies it.
fn record(node: Node<'_, '_>, who: Who) -> Option<Vec<Entry>> {
    let digits = |text: &&str| text.len() <= 32 && text.bytes().all(|byte| byte.is_ascii_digit());
    let id = text(node, "DATAID").filter(digits)?;
    let version = text(node, "VERSIONNUM").filter(digits)?;
    let reference = text(node, "REFERENCE_NUMBER").filter(|text| {
        text.len() <= 80
            && text.bytes().all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'-'))
    })?;
    let names = ["NAME", "FIRST_NAME", "SECOND_NAME", "THIRD_NAME", "FOURTH_NAME"];
    let name = names.iter().filter_map(|name| text(node, name)).collect::<Vec<_>>().join(" ");
    if name.is_empty() {
        return None;
    }
    let mut entry = Entry::new(id, name);
    entry.who = Some(who);
    entry.version = Some(version.to_owned());
    entry.reference = Some(reference.to_owned());
    entry.reason = Some(text(node, "UN_LIST_TYPE")?.to_owned());
    entry.since = Some(text(node, "LISTED_ON").filter(|text| text.len() <= 64)?.to_owned());
    entry.country = countries(node);
    let aliases = match who {
        Who::Company => "ENTITY_ALIAS",
        Who::Person => "INDIVIDUAL_ALIAS",
    };
    let mut out = vec![entry];
    for alias in children(node, aliases) {
        // An empty alias is how the list says that there is none.
        let Some(name) = text(alias, "ALIAS_NAME") else { continue };
        let quality = text(alias, "QUALITY");
        let strong = quality.is_some_and(|text| {
            matches!(text.to_ascii_lowercase().as_str(), "good" | "good quality" | "strong")
        });
        let trust = if strong { Trust::Strong } else { Trust::Weak };
        out.push(out[0].also(name, trust, quality.map(str::to_owned)));
    }
    Some(out)
}

/// Countries of the addresses of an organization or of the nationality of a person.
fn countries(node: Node<'_, '_>) -> Option<String> {
    let mut out: Vec<&str> = children(node, "ENTITY_ADDRESS")
        .filter_map(|address| text(address, "COUNTRY"))
        .chain(
            children(node, "NATIONALITY")
                .flat_map(|node| children(node, "VALUE"))
                .filter_map(|value| value.text()),
        )
        .map(str::trim)
        .filter(|country| !country.is_empty())
        .collect();
    out.dedup();
    (!out.is_empty()).then(|| out.join(", "))
}
