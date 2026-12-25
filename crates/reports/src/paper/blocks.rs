//! The content of a part as blocks that can be set on paper. The page and the paper come
//! from the same HTML, so they cannot say different things.

use std::iter::repeat_n;

use serde::Serialize;

use super::{
    chart::{self, Chart},
    markup::{self, Element, Node},
};

/// Longest column that still earns more room than the others.
const WIDEST: usize = 48;
/// Letters that fit where a line or a point is drawn.
const DRAWN: usize = 6;

/// A stretch of text with one look.
#[derive(Debug, Clone, Default, PartialEq, Serialize)]
pub struct Span {
    pub text: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub look: Option<&'static str>,
    /// How sure the fact is, drawn as a line before the words.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub line: Option<String>,
    /// Where something stands, drawn as a map symbol.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub mark: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub link: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Column {
    pub name: String,
    pub number: bool,
    /// Room it takes next to the others. Nothing when it only needs its own width.
    pub share: Option<f64>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Table {
    pub caption: String,
    pub columns: Vec<Column>,
    pub rows: Vec<Row>,
    pub foot: Vec<Row>,
}

/// A name with its value: a fact, a figure or something that happened on a day.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Pair {
    pub name: Vec<Span>,
    pub value: Vec<Block>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Bar {
    pub name: String,
    pub share: f64,
    pub value: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Block {
    Title {
        level: u8,
        spans: Vec<Span>,
    },
    Text {
        look: &'static str,
        spans: Vec<Span>,
    },
    List {
        ordered: bool,
        items: Vec<Vec<Block>>,
    },
    /// Named values, one per line or side by side.
    Facts {
        lines: bool,
        rows: Vec<Pair>,
    },
    Figures {
        rows: Vec<Pair>,
    },
    Timeline {
        rows: Vec<Pair>,
    },
    Table(Table),
    Note {
        tone: &'static str,
        blocks: Vec<Block>,
    },
    Quote {
        blocks: Vec<Block>,
    },
    Bars {
        rows: Vec<Bar>,
    },
    Code {
        text: String,
    },
    Chart(Box<Chart>),
}

pub fn read(html: &str) -> Vec<Block> {
    Flow::of(&markup::read(html), false)
}

/// Gathers blocks from top to bottom. Loose text becomes a paragraph where a block begins.
struct Flow {
    /// In a cell or a value, small print goes on its own line.
    cell: bool,
    blocks: Vec<Block>,
    spans: Vec<Span>,
}

impl Flow {
    fn of(nodes: &[Node], cell: bool) -> Vec<Block> {
        let mut flow = Self { cell, blocks: Vec::new(), spans: Vec::new() };
        flow.nodes(nodes, &Span::default());
        flow.end("body");
        flow.blocks
    }

    fn nodes(&mut self, nodes: &[Node], look: &Span) {
        let mut beside = false;
        for node in nodes {
            match node {
                Node::Text(text) => self.write(text, look),
                Node::Element(item) => {
                    // The page keeps two elements in a row apart with its style sheet.
                    if beside {
                        self.write(" ", look);
                    }
                    self.element(item, look);
                }
            }
            beside = matches!(node, Node::Element(_));
        }
    }

    fn write(&mut self, text: &str, look: &Span) {
        let mut out = String::new();
        for letter in text.chars() {
            let gap = letter.is_whitespace() && letter != '\u{a0}';
            let after = out.chars().next_back();
            let before = after.or_else(|| self.spans.last()?.text.chars().next_back());
            if !gap {
                out.push(letter);
            } else if before.is_some_and(|last| last != ' ') {
                out.push(' ');
            }
        }
        if !out.is_empty() {
            self.spans.push(Span { text: out, ..look.clone() });
        }
    }

    /// Closes the paragraph being gathered.
    fn end(&mut self, look: &'static str) {
        let mut spans = std::mem::take(&mut self.spans);
        if let Some(last) = spans.last_mut() {
            last.text.truncate(last.text.trim_end_matches(' ').len());
        }
        let said =
            |span: &Span| span.line.is_some() || span.mark.is_some() || !span.text.is_empty();
        spans.retain(said);
        if !spans.is_empty() {
            self.blocks.push(Block::Text { look, spans });
        }
    }

    /// Puts a block of its own between the text around it.
    fn block(&mut self, block: Option<Block>) {
        self.end("body");
        self.blocks.extend(block);
    }

    fn paragraph(&mut self, item: &Element, look: &'static str) {
        self.end("body");
        self.nodes(&item.children, &Span::default());
        self.end(look);
    }

    fn element(&mut self, item: &Element, look: &Span) {
        let styled = |name| Span { look: Some(name), ..look.clone() };
        match item.name.as_str() {
            // The words behind a drawing are in the text next to it.
            "svg" | "script" | "style" | "form" | "button" | "input" | "select" | "textarea"
            | "nav" | "dialog" | "template" | "i" => {}
            _ if item.attribute("aria-hidden") == Some("true") || item.has("sr") => {}
            "strong" | "b" => self.nodes(&item.children, &styled("strong")),
            "code" => self.nodes(&item.children, &styled("code")),
            "small" if self.cell => self.paragraph(item, "small"),
            "small" => {
                self.write(" ", look);
                self.nodes(&item.children, &styled("small"));
            }
            "a" => self.link(item, look),
            "span" => self.span(item, look),
            "br" => self.end("body"),
            "em" | "time" | "abbr" | "mark" | "label" | "bdi" => self.nodes(&item.children, look),
            _ => self.container(item),
        }
    }

    fn link(&mut self, item: &Element, look: &Span) {
        let public = item.attribute("href").filter(|href| href.starts_with("https://"));
        self.nodes(&item.children, &Span { link: public.map(str::to_owned), ..look.clone() });
    }

    fn span(&mut self, item: &Element, look: &Span) {
        let code = |name| item.attribute(name).map(str::to_owned);
        if item.has("line") || item.has("mark") {
            let (line, mark) = (code("data-line"), code("data-mark"));
            self.spans.push(Span { text: item.text(), line, mark, ..look.clone() });
        } else if item.has("muted") {
            self.nodes(&item.children, &Span { look: Some("muted"), ..look.clone() });
        } else {
            self.nodes(&item.children, look);
        }
    }

    fn container(&mut self, item: &Element) {
        let inside = |item: &Element, cell| Self::of(&item.children, cell);
        match item.name.as_str() {
            "p" if item.has("ask") => self.paragraph(item, "ask"),
            "p" if item.has("answer") => self.paragraph(item, "answer"),
            "p" if item.has("source") || item.has("muted") => self.paragraph(item, "source"),
            "p" if item.has("strong") => self.title(item, 2),
            "p" => self.paragraph(item, "body"),
            "h1" | "h2" | "h3" => self.title(item, 1),
            "h4" | "h5" | "h6" | "summary" | "legend" => self.title(item, 2),
            "ol" if item.has("history") => self.block(timeline(item)),
            "ul" if item.has("items") => self.records(item),
            "ul" | "ol" => self.block(Some(Block::List {
                ordered: item.name == "ol",
                items: item.elements().map(|item| inside(item, false)).collect(),
            })),
            "dl" => self.block(Some(pairs(item))),
            "table" => self.block(Some(table(item)).filter(Table::says).map(Block::Table)),
            "blockquote" => self.block(Some(Block::Quote { blocks: inside(item, false) })),
            "pre" => self.block(Some(Block::Code { text: item.text() })),
            "figure" if item.has("chart") => match chart::read(item) {
                Some(chart) => self.block(Some(Block::Chart(Box::new(chart)))),
                None => self.inside(item),
            },
            "figcaption" => {
                for part in item.elements() {
                    if part.name == "b" {
                        self.title(part, 2)
                    } else {
                        self.paragraph(part, "source")
                    }
                }
            }
            _ if item.has("note") => {
                self.block(Some(Block::Note { tone: tone(item), blocks: inside(item, false) }));
            }
            _ if item.has("rows") => self.block(Some(bars(item))),
            _ if item.has("meta") => self.sentences(item),
            _ => self.inside(item),
        }
    }

    fn inside(&mut self, item: &Element) {
        self.end("body");
        self.blocks.extend(Self::of(&item.children, self.cell));
    }

    /// A list of records. The name of each one is smaller than the title of the list.
    fn records(&mut self, item: &Element) {
        self.end("body");
        for block in item.elements().flat_map(|item| Self::of(&item.children, self.cell)) {
            self.blocks.push(match block {
                Block::Title { spans, .. } => Block::Title { level: 2, spans },
                other => other,
            });
        }
    }

    /// Short facts that the page sets side by side, one after the other.
    fn sentences(&mut self, item: &Element) {
        self.end("body");
        for part in item.elements() {
            let last = self.spans.last().and_then(|span| span.text.chars().next_back());
            if last.is_some() {
                self.write(if last == Some('.') { " " } else { ". " }, &Span::default());
            }
            self.element(part, &Span::default());
        }
        self.end("source");
    }

    fn title(&mut self, item: &Element, level: u8) {
        self.end("body");
        self.nodes(&item.children, &Span::default());
        let spans = std::mem::take(&mut self.spans);
        self.block((!spans.is_empty()).then_some(Block::Title { level, spans }));
    }
}

fn tone(item: &Element) -> &'static str {
    let known = ["good", "warn", "review", "bad"];
    known.into_iter().find(|tone| item.has(tone)).unwrap_or("plain")
}

/// Facts read as lines of name and value. Figures are the few big numbers of a record.
fn pairs(item: &Element) -> Block {
    let mut rows: Vec<Pair> = Vec::new();
    for entry in item.all(&|entry| entry.name == "dt" || entry.name == "dd") {
        if entry.name == "dt" {
            rows.push(Pair { name: spans(&entry.children), value: Vec::new() });
        } else if let Some(last) = rows.last_mut() {
            last.value.extend(Flow::of(&entry.children, true));
        }
    }
    if item.has("figures") {
        Block::Figures { rows }
    } else {
        Block::Facts { lines: item.has("lines"), rows }
    }
}

/// The text of an element that holds a single line.
fn spans(nodes: &[Node]) -> Vec<Span> {
    let blocks = Flow::of(nodes, false).into_iter();
    let spans = blocks.filter_map(|block| match block {
        Block::Text { spans, .. } | Block::Title { spans, .. } => Some(spans),
        _ => None,
    });
    spans.flatten().collect()
}

fn timeline(item: &Element) -> Option<Block> {
    let rows = item.elements().map(|moment| {
        let when = moment.elements().find(|part| part.name == "time");
        let said = moment.elements().filter(|part| part.name != "time");
        Pair {
            name: when.map(|time| spans(&time.children)).unwrap_or_default(),
            value: said.flat_map(|part| Flow::of(&part.children, true)).collect(),
        }
    });
    let rows: Vec<Pair> = rows.collect();
    (!rows.is_empty()).then_some(Block::Timeline { rows })
}

fn bars(item: &Element) -> Block {
    let rows = item.elements().map(|row| {
        let part = |class| row.classed(class).first().map(|part| part.text()).unwrap_or_default();
        let track = row.classed("track");
        let track = track.iter().flat_map(|track| track.elements()).next();
        let share = track.and_then(|bar| bar.style("--v")).and_then(|share| share.parse().ok());
        let mut value = part("num");
        // Its proportion follows in small print.
        if let Some(rate) = row.named("small").first().map(|rate| rate.text())
            && let Some(count) = value.strip_suffix(&rate)
        {
            value = format!("{} ({rate})", count.trim_end());
        }
        Bar { name: part("name"), share: share.unwrap_or_default(), value }
    });
    Block::Bars { rows: rows.collect() }
}

type Row = Vec<Vec<Block>>;

fn cells(row: &Element) -> Row {
    let cells = row.elements().flat_map(|cell| {
        let wide = cell.attribute("colspan").and_then(|wide| wide.parse::<usize>().ok());
        let rest = wide.unwrap_or(1).clamp(1, 50) - 1;
        std::iter::once(Flow::of(&cell.children, true)).chain(repeat_n(Vec::new(), rest))
    });
    cells.collect()
}

/// Every row with as many cells as there are columns. A column without a name or any content is
/// one of buttons, which do not reach the paper.
pub(super) fn table(item: &Element) -> Table {
    let group = |name: &str| -> Vec<&Element> {
        item.named(name).into_iter().flat_map(Element::elements).collect()
    };
    let heads: Vec<&Element> =
        group("thead").last().map(|row| row.elements().collect()).unwrap_or_default();
    let read = |name: &str| group(name).into_iter().map(cells).collect::<Vec<Row>>();
    let (mut rows, mut foot) = (read("tbody"), read("tfoot"));
    let width = rows.iter().chain(&foot).map(Vec::len).chain([heads.len()]).max();
    let named = |index: usize| heads.get(index).is_some_and(|head| !head.text().is_empty());
    let filled = |index: usize| {
        rows.iter().chain(&foot).filter_map(|row| row.get(index)).any(|cell| !cell.is_empty())
    };
    let kept: Vec<usize> =
        (0..width.unwrap_or_default()).filter(|index| named(*index) || filled(*index)).collect();
    for row in rows.iter_mut().chain(&mut foot) {
        let mut cells = std::mem::take(row);
        let take = |index: &usize| cells.get_mut(*index).map(std::mem::take).unwrap_or_default();
        *row = kept.iter().map(take).collect();
    }
    let columns = kept.iter().enumerate().map(|(place, index)| {
        let head = heads.get(*index);
        let (name, is) =
            (head.map(|head| head.text()), |class| head.is_some_and(|head| head.has(class)));
        let name = name.unwrap_or_default();
        let own = is("num") || is("fit");
        let share = (!own).then(|| share(&name, rows.iter().filter_map(|row| row.get(place))));
        Column { number: is("num"), name, share }
    });
    Table {
        caption: item.named("caption").first().map(|caption| caption.text()).unwrap_or_default(),
        columns: columns.collect(),
        rows,
        foot,
    }
}

/// How wide a column of text should be, from how much it says.
fn share<'a>(name: &str, cells: impl Iterator<Item = &'a Vec<Block>>) -> f64 {
    let lengths =
        cells.map(|cell| cell.iter().map(Block::room).max().unwrap_or_default().min(WIDEST));
    let lengths: Vec<usize> = lengths.collect();
    let mean = lengths.iter().sum::<usize>() / lengths.len().max(1);
    let most = lengths.iter().copied().max().unwrap_or_default();
    (((mean + most) / 2).max(name.chars().count()).max(8) as f64).sqrt()
}

/// The same content as plain lines, for whoever reads the data file.
pub fn text(html: &str) -> String {
    read(html).iter().flat_map(Block::lines).collect::<Vec<_>>().join("\n")
}

fn joined(spans: &[Span]) -> String {
    spans.iter().map(|span| span.text.as_str()).collect::<String>().trim().to_owned()
}

fn told(blocks: &[Block]) -> String {
    blocks.iter().flat_map(Block::lines).collect::<Vec<_>>().join(". ")
}

impl Block {
    /// Letters of its longest line.
    fn room(&self) -> usize {
        let drawn = match self {
            Self::Text { spans, .. } => {
                spans.iter().any(|span| span.line.is_some() || span.mark.is_some())
            }
            _ => false,
        };
        let lines = self.lines().iter().map(|line| line.chars().count()).max();
        lines.unwrap_or_default() + if drawn { DRAWN } else { 0 }
    }

    fn lines(&self) -> Vec<String> {
        let pairs = |rows: &[Pair]| -> Vec<String> {
            rows.iter().map(|row| format!("{}: {}", joined(&row.name), told(&row.value))).collect()
        };
        match self {
            Self::Title { spans, .. } | Self::Text { spans, .. } => vec![joined(spans)],
            Self::List { items, .. } => items.iter().map(|item| told(item)).collect(),
            Self::Facts { rows, .. } | Self::Figures { rows } | Self::Timeline { rows } => {
                pairs(rows)
            }
            Self::Table(table) => table.lines(),
            Self::Note { blocks, .. } | Self::Quote { blocks } => {
                blocks.iter().flat_map(Self::lines).collect()
            }
            Self::Bars { rows } => {
                rows.iter().map(|row| format!("{}: {}", row.name, row.value)).collect()
            }
            Self::Code { text } => vec![text.clone()],
            Self::Chart(chart) => chart.lines(),
        }
    }
}

impl Table {
    fn says(&self) -> bool {
        !self.columns.is_empty()
    }

    pub(super) fn lines(&self) -> Vec<String> {
        let row = |cells: &Row| {
            let cells = self.columns.iter().zip(cells).filter_map(|(column, cell)| {
                let said = told(cell);
                let line = if column.name.is_empty() {
                    said.clone()
                } else {
                    format!("{}: {said}", column.name)
                };
                (!said.is_empty()).then_some(line)
            });
            cells.collect::<Vec<_>>().join("; ")
        };
        let caption = Some(self.caption.clone()).filter(|caption| !caption.is_empty());
        caption.into_iter().chain(self.rows.iter().chain(&self.foot).map(row)).collect()
    }
}
