//! A page as Traza read it, with every noted value marked in its place.
//!
//! The browser finds where a selection begins by counting the letters of the page, so drawing it
//! adds none: the tabs and line ends that separate cells stay inside them.

use std::ops::Range;

use traza_kit::text::excerpt;
use traza_web::{Html, html};

use super::href;
use crate::{
    document::{Document, PageText},
    extraction::ExtractionView,
    inspect::Media,
};

/// Letters shown around a value read from a text, and rows around one read from a table.
const SOME_LETTERS: usize = 160;
const SOME_ROWS: usize = 2;

/// The words of a page. Rows with several cells look like the table they come from.
pub(super) fn draw(page: &PageText, values: &[ExtractionView], document: &Document) -> Html {
    let text = page.text.as_deref().unwrap_or_default();
    let marked = Marked { text, marks: marks(text, values, page.page_number) };
    let lines = lines(text, document.media_type);
    html! {
        @for block in lines.chunk_by(|line, next| line.tabular == next.tabular) {
            @if block.iter().any(|line| line.tabular) {
                (marked.table(&block.iter().map(Some).collect::<Vec<_>>()))
            } @else {
                @for line in block { (marked.words(line.place.clone())) }
            }
        }
    }
}

/// A value where it was read, with what surrounds it: some words in a text; in a table, its
/// headings and the rows next to it. `place` counts characters.
pub(super) fn surroundings(text: &str, place: Range<usize>, media: Media) -> Html {
    let letters = letters(text);
    let at = |letter: usize| letters.get(letter).copied().unwrap_or(text.len());
    let near = at(place.start.saturating_sub(SOME_LETTERS))..at(place.end + SOME_LETTERS);
    let place = at(place.start)..at(place.end);
    let marked = Marked { text, marks: vec![Mark { place: place.clone(), view: None }] };
    let lines = lines(text, media);
    let first = lines.partition_point(|line| line.place.end <= place.start);
    let last = lines.partition_point(|line| line.place.start < place.end);
    let tabular = first < last && lines[first..last].iter().all(|line| line.tabular);
    // Neither the table next to a sentence nor the text next to a table say anything about it.
    let other = |line: &Line| line.tabular != tabular;
    let top = lines[..first].iter().rposition(other).map_or(0, |line| line + 1);
    let bottom = lines[last..].iter().position(other).map_or(lines.len(), |line| last + line);
    if !tabular {
        let edge = |line: usize| lines.get(line).map_or(text.len(), |line| line.place.start);
        return marked.sentence(near.start.max(edge(top))..near.end.min(edge(bottom)));
    }
    let (from, to) = (first.saturating_sub(SOME_ROWS).max(top), (last + SOME_ROWS).min(bottom));
    let mut rows = Vec::new();
    if from > top {
        rows.push(Some(&lines[top]));
    }
    if from > top + 1 {
        rows.push(None);
    }
    rows.extend(lines[from..to].iter().map(Some));
    if to < bottom {
        rows.push(None);
    }
    marked.table(&rows)
}

/// Where each character of a text begins, in bytes, and where the last one ends.
fn letters(text: &str) -> Vec<usize> {
    text.char_indices().map(|(at, _)| at).chain([text.len()]).collect()
}

/// A line of the page, in bytes, and whether it is a row of a table.
struct Line {
    place: Range<usize>,
    tabular: bool,
}

fn lines(text: &str, media: Media) -> Vec<Line> {
    let mut start = 0;
    let mut lines: Vec<_> = text
        .split_inclusive('\n')
        .map(|line| {
            let place = start..start + line.len();
            start = place.end;
            Line { place, tabular: media != Media::Pdf && line.contains('\t') }
        })
        .collect();
    if matches!(media, Media::Excel | Media::Csv) {
        // A row of a sheet with one cell belongs to the table around it.
        let first = lines.iter().position(|line| line.tabular);
        let last = lines.iter().rposition(|line| line.tabular);
        if let (Some(first), Some(last)) = (first, last) {
            lines[first..=last].iter_mut().for_each(|line| line.tabular = true);
        }
    }
    lines
}

/// The part of the page a value was read from, in bytes, and the value it leads to.
struct Mark<'a> {
    place: Range<usize>,
    view: Option<&'a ExtractionView>,
}

/// The marks of a page in reading order. Two values can share part of a sentence, which belongs
/// to the first of them so that no word is drawn twice.
fn marks<'a>(text: &str, values: &'a [ExtractionView], number: u32) -> Vec<Mark<'a>> {
    let letters = letters(text);
    let mut found: Vec<_> = values
        .iter()
        .filter(|view| view.extraction.locator.page_number == number)
        .filter_map(|view| {
            let place = &view.extraction.locator;
            let place = *letters.get(place.start?)?..*letters.get(place.end?)?;
            Some(Mark { place, view: Some(view) })
        })
        .collect();
    found.sort_by_key(|mark| (mark.place.start, std::cmp::Reverse(mark.place.end)));
    let mut free = 0;
    found.retain_mut(|mark| {
        mark.place.start = mark.place.start.max(free);
        free = free.max(mark.place.end);
        !mark.place.is_empty()
    });
    found
}

struct Marked<'a> {
    text: &'a str,
    marks: Vec<Mark<'a>>,
}

impl Marked<'_> {
    fn words(&self, part: Range<usize>) -> Html {
        let first = self.marks.partition_point(|mark| mark.place.end <= part.start);
        let mut at = part.start;
        let mut pieces = Vec::new();
        for mark in self.marks[first..].iter().take_while(|mark| mark.place.start < part.end) {
            let place = mark.place.start.max(part.start)..mark.place.end.min(part.end);
            pieces.push(html! { (&self.text[at..place.start]) (self.mark(mark, place.clone())) });
            at = place.end;
        }
        html! { @for piece in &pieces { (piece) } (&self.text[at..part.end]) }
    }

    /// The words of a value, which lead to it. A value read across several cells has a mark in
    /// each one with words. The first carries its name and is the one the keyboard stops at.
    fn mark(&self, mark: &Mark<'_>, place: Range<usize>) -> Html {
        let first = place.start == mark.place.start;
        let words = &self.text[place];
        if words.trim().is_empty() {
            return html! { (words) };
        }
        let Some(view) = mark.view else { return html! { mark { (words) } } };
        let item = &view.extraction;
        let value = excerpt(view.value.as_deref().unwrap_or_default(), 80);
        html! {
            mark id=[first.then(|| format!("dato-{}", item.extraction_id))] {
                a href=(href(&item.case_id, &format!("valores/{}", item.extraction_id)))
                    tabindex=[(!first).then_some("-1")] title={ (item.label) ", " (value) } { (words) }
            }
        }
    }

    /// Part of a text around its mark. A word cut in half is left out.
    fn sentence(&self, part: Range<usize>) -> Html {
        let place = self.marks.first().map_or(part.end..part.end, |mark| mark.place.clone());
        let (mut before, mut after) =
            (&self.text[part.start..place.start], &self.text[place.end..part.end]);
        let halves = |at: usize| {
            let (left, right) = self.text.split_at(at);
            let ends = left.chars().next_back().is_none_or(char::is_whitespace);
            !ends && !right.chars().next().is_none_or(char::is_whitespace)
        };
        if halves(part.start) {
            before = before.find(char::is_whitespace).map_or("", |cut| before[cut..].trim_start());
        }
        if halves(part.end) {
            after = after.rfind(char::is_whitespace).map_or("", |cut| after[..cut].trim_end());
        }
        html! {
            span.muted { @if part.start > 0 { "… " } (before) }
            mark { (&self.text[place]) }
            span.muted { (after) @if part.end < self.text.len() { " …" } }
        }
    }

    /// Rows as a table. An empty place says that some rows are left out.
    fn table(&self, rows: &[Option<&Line>]) -> Html {
        let cells = |line: &Line| self.text[line.place.clone()].split_inclusive('\t').count();
        let width = rows.iter().flatten().map(|line| cells(line)).max().unwrap_or(1);
        let row = |line: &Line| {
            let count = cells(line);
            let mut start = line.place.start;
            let cells = self.text[line.place.clone()].split_inclusive('\t').enumerate();
            let cells = cells.map(|(index, cell)| {
                let place = start..start + cell.len();
                start = place.end;
                // The last cell takes the room of the ones its row does not have.
                let room = if index + 1 == count { width - index } else { 1 };
                html! { td colspan=[(room > 1).then_some(room)] { (self.words(place)) } }
            });
            html! { @for cell in cells { (cell) } }
        };
        html! {
            div.table tabindex="0" role="region" aria-label="Tabla de esta página" {
                table { tbody {
                    @for line in rows {
                        tr { @match line { Some(line) => (row(line)), None => td.muted colspan=(width) { "…" } } }
                    }
                } }
            }
        }
    }
}
