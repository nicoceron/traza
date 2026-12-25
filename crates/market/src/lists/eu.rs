//! The consolidated financial sanctions of the European Union, in XML.

use roxmltree::{Document, Node};
use traza_kit::{Error, Result};

use super::entry::{Entry, Trust, Who};

pub const FILE: &str =
    "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content";

/// The complete file is several times larger than any other list.
pub const BYTES: usize = 64_000_000;

fn changed(what: &str) -> Error {
    tracing::warn!(what, "the EU publication has another shape");
    Error::unavailable("EU_FORMAT_INVALID", "La lista cambió de formato y Traza no la puede leer.")
}

/// Every name in the list and when it was generated.
pub fn read(body: &[u8]) -> Result<(Vec<Entry>, Option<String>)> {
    let text = std::str::from_utf8(body).map_err(|_| changed("encoding"))?;
    let document = Document::parse(text).map_err(|_| changed("document"))?;
    let root = document.root_element();
    if root.tag_name().name() != "export" {
        return Err(changed("root"));
    }
    let mut entries = Vec::new();
    for node in children(root, "sanctionEntity") {
        entries.extend(record(node).ok_or_else(|| changed("record"))?);
    }
    if entries.is_empty() {
        return Err(Error::unavailable(
            "EU_EMPTY_PUBLICATION",
            "La fuente entregó una lista vacía.",
        ));
    }
    Ok((entries, attribute(root, "generationDate").map(str::to_owned)))
}

fn children<'a, 'i>(
    node: Node<'a, 'i>,
    name: &'static str,
) -> impl Iterator<Item = Node<'a, 'i>> + use<'a, 'i> {
    node.children().filter(move |child| child.tag_name().name() == name)
}

fn attribute<'a>(node: Node<'a, '_>, name: &str) -> Option<&'a str> {
    node.attribute(name).map(str::trim).filter(|text| !text.is_empty())
}

fn record(node: Node<'_, '_>) -> Option<Vec<Entry>> {
    let id = attribute(node, "logicalId")?;
    let who = match attribute(children(node, "subjectType").next()?, "code")? {
        "person" => Who::Person,
        _ => Who::Company,
    };
    let rule = children(node, "regulation").next();
    let country = ["citizenship", "address"].iter().find_map(|name| {
        children(node, name).find_map(|place| attribute(place, "countryDescription"))
    });
    let mut out: Vec<Entry> = Vec::new();
    for alias in children(node, "nameAlias") {
        let Some(name) = attribute(alias, "wholeName") else { continue };
        if let Some(first) = out.first() {
            let strong = attribute(alias, "strong") != Some("false");
            let trust = if strong { Trust::Strong } else { Trust::Weak };
            out.push(first.also(name, trust, None));
            continue;
        }
        let mut entry = Entry::new(id, name);
        entry.who = Some(who);
        entry.reference = attribute(node, "euReferenceNumber").map(str::to_owned);
        entry.reason = rule.and_then(|rule| attribute(rule, "programme")).map(str::to_owned);
        entry.authority = rule.and_then(|rule| attribute(rule, "numberTitle")).map(str::to_owned);
        entry.since = rule.and_then(|rule| attribute(rule, "publicationDate")).map(str::to_owned);
        entry.url = rule
            .and_then(|rule| children(rule, "publicationUrl").next()?.text())
            .map(|text| text.trim().to_owned());
        entry.country = country.map(str::to_owned);
        out.push(entry);
    }
    (!out.is_empty()).then_some(out)
}
