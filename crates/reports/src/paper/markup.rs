//! Reads the HTML that this application writes, so the same content can be set on paper or
//! leave the application. It is not a browser: it trusts well formed markup.

use traza_web::Html;

/// Elements that run into the words around them. The rest stand apart from them.
const RUNNING: [&str; 10] = ["a", "abbr", "b", "bdi", "code", "em", "i", "span", "strong", "time"];

/// Elements that never have content.
const VOID: [&str; 7] = ["br", "hr", "img", "input", "link", "meta", "wbr"];

/// What only works inside the application.
const LIVE: [&str; 11] = [
    "button", "dialog", "form", "iframe", "input", "nav", "script", "select", "style", "template",
    "textarea",
];

#[derive(Debug, Clone, PartialEq)]
pub enum Node {
    Text(String),
    Element(Element),
}

#[derive(Debug, Clone, PartialEq, Default)]
pub struct Element {
    pub name: String,
    attributes: Vec<(String, String)>,
    pub children: Vec<Node>,
}

impl Element {
    pub fn attribute(&self, name: &str) -> Option<&str> {
        self.attributes.iter().find(|(known, _)| known == name).map(|(_, value)| value.as_str())
    }

    pub fn has(&self, class: &str) -> bool {
        self.attribute("class").is_some_and(|all| all.split_whitespace().any(|one| one == class))
    }

    /// A value the page passes to its style sheet, such as `--v` in `--v:12;--c:var(--s1)`.
    pub fn style(&self, property: &str) -> Option<&str> {
        let mut rules = self.attribute("style")?.split(';').filter_map(|rule| rule.split_once(':'));
        rules.find(|(name, _)| name.trim() == property).map(|(_, value)| value.trim())
    }

    pub fn elements(&self) -> impl Iterator<Item = &Self> {
        self.children.iter().filter_map(|node| match node {
            Node::Element(item) => Some(item),
            Node::Text(_) => None,
        })
    }

    /// Every element inside this one that passes the test, in reading order.
    pub fn all<'a>(&'a self, test: &dyn Fn(&Self) -> bool) -> Vec<&'a Self> {
        let mut found = Vec::new();
        for item in self.elements() {
            if test(item) {
                found.push(item);
            }
            found.extend(item.all(test));
        }
        found
    }

    /// Whether it points somewhere that opens without this application.
    fn public(&self) -> bool {
        self.attribute("href").is_some_and(|href| href.starts_with("https://"))
    }

    /// A line that only sends to another page of the application, or a picture that lives in it.
    fn leads_inside(&self) -> bool {
        match self.name.as_str() {
            "img" => !self.attribute("src").is_some_and(|src| src.starts_with("data:image/")),
            "p" | "li" | "small" => {
                let links = self.named("a");
                let inside =
                    links.iter().filter(|link| !link.public()).map(|link| link.text().len());
                let inside: usize = inside.sum();
                inside > 0 && inside == self.text().len()
            }
            _ => false,
        }
    }

    pub fn named(&self, name: &str) -> Vec<&Self> {
        self.all(&|item| item.name == name)
    }

    pub fn classed(&self, class: &str) -> Vec<&Self> {
        self.all(&|item| item.has(class))
    }

    /// Its words, without the space that only separates tags.
    pub fn text(&self) -> String {
        let mut out = String::new();
        gather(&self.children, &mut out);
        out.split_whitespace().collect::<Vec<_>>().join(" ")
    }
}

fn gather(nodes: &[Node], out: &mut String) {
    for node in nodes {
        match node {
            Node::Text(text) => out.push_str(text),
            Node::Element(item) => {
                let edge = if RUNNING.contains(&item.name.as_str()) { "" } else { " " };
                out.push_str(edge);
                gather(&item.children, out);
                out.push_str(edge);
            }
        }
    }
}

pub fn read(html: &str) -> Vec<Node> {
    // The first element stands for the whole fragment.
    let mut open = vec![Element::default()];
    let mut rest = html;
    while let Some(start) = rest.find('<') {
        put(&mut open, text(&rest[..start]));
        rest = &rest[start + 1..];
        if let Some(comment) = rest.strip_prefix("!--") {
            rest = comment.split_once("-->").map_or("", |(_, after)| after);
            continue;
        }
        let end = tag_end(rest);
        let tag = &rest[..end];
        rest = rest.get(end + 1..).unwrap_or_default();
        if let Some(name) = tag.strip_prefix('/') {
            close(&mut open, name.trim());
            continue;
        }
        let item = element(tag.trim_end_matches('/'));
        if VOID.contains(&item.name.as_str()) || tag.ends_with('/') {
            put(&mut open, Some(Node::Element(item)));
        } else {
            open.push(item);
        }
    }
    put(&mut open, text(rest));
    while open.len() > 1 {
        fold(&mut open);
    }
    open.pop().map(|root| root.children).unwrap_or_default()
}

fn text(raw: &str) -> Option<Node> {
    (!raw.is_empty()).then(|| Node::Text(plain(raw)))
}

fn put(open: &mut [Element], node: Option<Node>) {
    if let (Some(item), Some(node)) = (open.last_mut(), node) {
        item.children.push(node);
    }
}

/// Closes the innermost element into the one that holds it.
fn fold(open: &mut Vec<Element>) {
    let item = open.pop().map(Node::Element);
    put(open, item);
}

fn close(open: &mut Vec<Element>, name: &str) {
    if open.iter().skip(1).any(|item| item.name == name) {
        while open.last().is_some_and(|item| item.name != name) {
            fold(open);
        }
        fold(open);
    }
}

/// Where a tag ends. A `>` inside a quoted value does not end it.
fn tag_end(rest: &str) -> usize {
    let mut quoted = false;
    for (at, byte) in rest.bytes().enumerate() {
        match byte {
            b'"' => quoted = !quoted,
            b'>' if !quoted => return at,
            _ => {}
        }
    }
    rest.len()
}

fn element(tag: &str) -> Element {
    let (name, mut rest) = tag.split_once(char::is_whitespace).unwrap_or((tag, ""));
    let mut attributes = Vec::new();
    loop {
        rest = rest.trim_start();
        let end = rest.find(|letter: char| letter == '=' || letter.is_whitespace());
        let (key, after) = rest.split_at(end.unwrap_or(rest.len()));
        if key.is_empty() {
            break;
        }
        let quoted = after.strip_prefix("=\"").and_then(|value| value.split_once('"'));
        let (value, after) = quoted.unwrap_or(("", after.trim_start_matches('=')));
        attributes.push((key.to_owned(), plain(value)));
        rest = after;
    }
    Element { name: name.to_owned(), attributes, children: Vec::new() }
}

/// Text as it reads, without the marks that protect it inside HTML.
fn plain(raw: &str) -> String {
    if !raw.contains('&') {
        return raw.to_owned();
    }
    let known =
        [("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&#39;", "'"), ("&nbsp;", "\u{a0}")];
    let text = known.iter().fold(raw.to_owned(), |text, (mark, letter)| text.replace(mark, letter));
    text.replace("&amp;", "&")
}

fn protect(text: &str, out: &mut String) {
    for letter in text.chars() {
        match letter {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            other => out.push(other),
        }
    }
}

/// The same content without anything that acts on the application or points inside it, ready
/// to live in a file or in front of someone from outside. What could be folded is open.
pub fn still(drawn: Html) -> Html {
    let mut out = String::new();
    write(&read(&drawn.into_string()), &mut out);
    Html::from_already_escaped(out)
}

fn write(nodes: &[Node], out: &mut String) {
    for node in nodes {
        match node {
            Node::Text(text) => protect(text, out),
            Node::Element(item) if LIVE.contains(&item.name.as_str()) || item.leads_inside() => {}
            Node::Element(item) => write_element(item, out),
        }
    }
}

fn write_element(item: &Element, out: &mut String) {
    let public = item.public();
    let name = match item.name.as_str() {
        // A whole row that was a link is still a row.
        "a" if !public && !item.classed("track").is_empty() => "div",
        "a" if !public => "span",
        name => name,
    };
    out.push('<');
    out.push_str(name);
    if item.name == "details" && item.has("more") {
        out.push_str(" open");
    }
    for (key, value) in item.attributes.iter().filter(|(key, _)| public || key != "href") {
        if quiet(key) {
            out.push(' ');
            out.push_str(key);
            out.push_str("=\"");
            protect(value, out);
            out.push('"');
        }
    }
    out.push('>');
    if !VOID.contains(&name) {
        write(&item.children, out);
        out.push_str("</");
        out.push_str(name);
        out.push('>');
    }
}

/// Attributes that only say how something looks or reads.
fn quiet(name: &str) -> bool {
    match name.strip_prefix("data-") {
        Some(name) => ["label", "line", "mark", "size", "tip"].contains(&name),
        None => {
            !(name.starts_with("on")
                || ["id", "name", "for", "open", "tabindex", "target"].contains(&name))
        }
    }
}
