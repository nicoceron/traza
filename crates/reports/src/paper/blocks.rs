//! The content of a part as blocks that can be set on paper. The page and the paper come
//! from the same HTML, so they cannot say different things.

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
    pub rows: Vec<Vec<Vec<Block>>>,
    pub foot: Vec<Vec<Vec<Block>>>,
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
        for node in nodes {
            match node {
                Node::Text(text) => self.write(text, look),
                Node::Element(item) => self.element(item, look),
            }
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
            "small" => self.nodes(&item.children, &styled("small")),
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
            "p" => self.paragraph(item, "body"),
            "h1" | "h2" | "h3" => self.title(item, 1),
            "h4" | "h5" | "h6" | "summary" | "legend" => self.title(item, 2),
            "ol" if item.has("history") => self.block(timeline(item)),
            "ul" | "ol" => self.block(Some(Block::List {
                ordered: item.name == "ol",
                items: item.elements().map(|item| inside(item, false)).collect(),
            })),
            "dl" => self.block(Some(pairs(item))),
            "table" => self.block(Some(Block::Table(table(item)))),
            "blockquote" => self.block(Some(Block::Quote { blocks: inside(item, false) })),
            "pre" => self.block(Some(Block::Code { text: item.text() })),
            "figure" if item.has("chart") => {
                self.block(chart::read(item).map(Box::new).map(Block::Chart));
            }
            _ if item.has("note") => {
                self.block(Some(Block::Note { tone: tone(item), blocks: inside(item, false) }));
            }
            _ if item.has("rows") => self.block(Some(bars(item))),
            _ => {
                self.end("body");
                let blocks = inside(item, self.cell);
                self.blocks.extend(blocks);
            }
        }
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
        Bar { name: part("name"), share: share.unwrap_or_default(), value: part("num") }
    });
    Block::Bars { rows: rows.collect() }
}

pub(super) fn table(item: &Element) -> Table {
    let cells = |row: &Element| -> Vec<Vec<Block>> {
        row.elements().map(|cell| Flow::of(&cell.children, true)).collect()
    };
    let group = |name: &str| -> Vec<Vec<Vec<Block>>> {
        let groups = item.named(name);
        groups.iter().flat_map(|group| group.elements()).map(cells).collect()
    };
    let (rows, foot) = (group("tbody"), group("tfoot"));
    let heads = item.named("thead");
    let heads: Vec<&Element> = heads.iter().flat_map(|head| head.named("th")).collect();
    let columns = heads.iter().enumerate().map(|(index, head)| {
        let own = head.has("num") || head.has("fit");
        let share =
            (!own).then(|| share(&head.text(), rows.iter().filter_map(|row| row.get(index))));
        Column { name: head.text(), number: head.has("num"), share }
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
    pub(super) fn lines(&self) -> Vec<String> {
        let row = |cells: &Vec<Vec<Block>>| {
            let cells = self.columns.iter().zip(cells).filter_map(|(column, cell)| {
                let said = told(cell);
                (!said.is_empty()).then(|| format!("{}: {said}", column.name))
            });
            cells.collect::<Vec<_>>().join("; ")
        };
        let caption = Some(self.caption.clone()).filter(|caption| !caption.is_empty());
        caption.into_iter().chain(self.rows.iter().chain(&self.foot).map(row)).collect()
    }
}
