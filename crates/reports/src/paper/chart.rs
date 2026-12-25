//! A chart read back from its HTML, as positions from 0 to 100, to draw it again on paper.

use serde::Serialize;

use super::{
    blocks::{Table, table},
    markup::Element,
};

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Key {
    pub name: String,
    pub color: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Tick {
    pub at: f64,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Stroke {
    pub color: String,
    /// Points from the top left corner.
    pub points: Vec<(f64, f64)>,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Dot {
    pub x: f64,
    pub y: f64,
    pub color: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Post {
    /// Place among the periods, from zero.
    pub slot: usize,
    pub base: f64,
    pub height: f64,
    pub down: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Range {
    pub name: String,
    pub from: f64,
    pub width: f64,
    pub middle: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Share {
    pub width: f64,
    pub color: String,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(tag = "shape", rename_all = "snake_case")]
pub enum Plot {
    Axes {
        ticks: Vec<Tick>,
        labels: Vec<String>,
        strokes: Vec<Stroke>,
        dots: Vec<Dot>,
        posts: Vec<Post>,
    },
    Ranges {
        ticks: Vec<Tick>,
        rows: Vec<Range>,
    },
    Parts {
        parts: Vec<Share>,
    },
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct Chart {
    pub title: String,
    pub note: String,
    pub keys: Vec<Key>,
    pub plot: Option<Plot>,
    pub data: Option<Table>,
    /// Where its data is, when the paper keeps it apart.
    pub annex: Option<usize>,
}

pub fn read(figure: &Element) -> Option<Chart> {
    let captions = figure.named("figcaption");
    let caption = |name| {
        let part = captions
            .first()
            .and_then(|caption| caption.named(name).first().map(|part| part.text()));
        part.unwrap_or_default()
    };
    let keys = figure.classed("keys");
    let keys = keys.iter().flat_map(|keys| keys.elements()).map(|key| Key {
        name: key.text(),
        color: key.named("i").first().map_or_else(|| "s1".into(), |swatch| color(swatch)),
    });
    let chart = Chart {
        title: caption("b"),
        note: caption("span"),
        keys: keys.collect(),
        plot: plot(figure),
        data: figure.named("table").first().map(|data| table(data)),
        annex: None,
    };
    (chart.plot.is_some() || chart.data.is_some()).then_some(chart)
}

fn plot(figure: &Element) -> Option<Plot> {
    if let Some(area) = figure.classed("plot").first() {
        return Some(axes(area));
    }
    if let Some(area) = figure.classed("ranges").first() {
        return Some(ranges(area));
    }
    let area = figure.classed("parts");
    let parts = area.first()?.elements().map(|part| Share {
        width: number(part, "--v"),
        color: color(part),
        text: part.text(),
    });
    Some(Plot::Parts { parts: parts.collect() })
}

fn number(item: &Element, property: &str) -> f64 {
    item.style(property).and_then(|value| value.parse().ok()).unwrap_or_default()
}

/// Name of a series colour, without the way a style sheet refers to it.
fn name(value: &str) -> String {
    value.trim_start_matches("var(--").trim_end_matches(')').to_owned()
}

fn color(item: &Element) -> String {
    name(item.style("--c").unwrap_or("var(--s1)"))
}

fn ticks(area: Option<&&Element>, property: &str) -> Vec<Tick> {
    let marks = area.iter().flat_map(|area| area.elements()).filter(|mark| mark.name == "span");
    marks.map(|mark| Tick { at: number(mark, property), text: mark.text() }).collect()
}

fn axes(area: &Element) -> Plot {
    let strokes = area.named("path").into_iter().map(|path| Stroke {
        color: name(path.attribute("stroke").unwrap_or("var(--s1)")),
        points: points(path.attribute("d").unwrap_or_default()),
    });
    let dots = area.classed("dot").into_iter().map(|dot| Dot {
        x: number(dot, "--x"),
        y: number(dot, "--y"),
        color: color(dot),
    });
    let slots = area.classed("slots");
    let slots = slots.iter().flat_map(|slots| slots.elements()).enumerate();
    let posts = slots.filter_map(|(slot, period)| {
        let bars = period.classed("m");
        let bar = bars.first()?;
        let (base, height) = (number(bar, "--y"), number(bar, "--v"));
        Some(Post { slot, base, height, down: bar.has("down") })
    });
    let labels = area.classed("xs");
    Plot::Axes {
        ticks: ticks(area.classed("ys").first(), "--y"),
        labels: labels.iter().flat_map(|labels| labels.elements()).map(Element::text).collect(),
        strokes: strokes.collect(),
        dots: dots.collect(),
        posts: posts.collect(),
    }
}

/// The points of a line made of `M x y` and `L x y`.
fn points(path: &str) -> Vec<(f64, f64)> {
    let steps = path.split(['M', 'L']).filter_map(|step| {
        let (x, y) = step.split('h').next()?.trim().split_once(' ')?;
        Some((x.parse().ok()?, y.parse().ok()?))
    });
    steps.collect()
}

fn ranges(area: &Element) -> Plot {
    let rows = area.elements().filter(|row| !row.has("foot")).map(|row| {
        let (bar, middle) = (row.classed("m"), row.named("b"));
        let bar = |property| bar.first().map(|bar| number(bar, property)).unwrap_or_default();
        Range {
            name: row.named("span").first().map(|name| name.text()).unwrap_or_default(),
            from: bar("--x"),
            width: bar("--v"),
            middle: middle.first().map(|dot| number(dot, "--x")).unwrap_or_default(),
        }
    });
    let foot = area.classed("foot");
    let scale = foot.first().and_then(|foot| foot.classed("band").first().copied());
    Plot::Ranges { ticks: ticks(scale.as_ref(), "--x"), rows: rows.collect() }
}

impl Chart {
    /// Its title and its data, which is what a chart says in words.
    pub fn lines(&self) -> Vec<String> {
        let words = [&self.title, &self.note].into_iter().filter(|text| !text.is_empty()).cloned();
        words.chain(self.data.iter().flat_map(Table::lines)).collect()
    }
}
