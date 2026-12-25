use maud::{Html, ToHtml, html};

use crate::Req;

/// A column of a table.
#[derive(Clone)]
pub struct Column {
    pub label: String,
    pub num: bool,
    pub fit: bool,
    /// Value of `?orden=` that sorts by this column.
    pub sort: Option<String>,
}

impl Column {
    pub fn new(label: impl Into<String>) -> Self {
        Self { label: label.into(), num: false, fit: false, sort: None }
    }
    /// Right aligned with tabular figures.
    pub fn num(label: impl Into<String>) -> Self {
        Self { num: true, ..Self::new(label) }
    }
    /// As narrow as its content.
    pub fn fit(label: impl Into<String>) -> Self {
        Self { fit: true, ..Self::new(label) }
    }
    #[must_use]
    pub fn sort(mut self, value: &str) -> Self {
        self.sort = Some(value.into());
        self
    }
}

impl From<&str> for Column {
    fn from(label: &str) -> Self {
        Self::new(label)
    }
}

/// One table cell.
pub struct Cell(pub Html);

pub fn cell(value: impl ToHtml) -> Cell {
    Cell(value.to_html())
}

/// A number cell. `None` reads as a dash with its meaning.
pub fn num(value: Option<impl ToHtml>) -> Cell {
    Cell(match value {
        Some(value) => value.to_html(),
        None => html! { span.muted title="La fuente no trae este dato" { "Sin dato" } },
    })
}

impl From<Html> for Cell {
    fn from(value: Html) -> Self {
        Self(value)
    }
}

impl From<String> for Cell {
    fn from(value: String) -> Self {
        Self(html! { (value) })
    }
}

impl From<&str> for Cell {
    fn from(value: &str) -> Self {
        Self(html! { (value) })
    }
}

/// Rows of records. On small screens each row becomes a labelled block, unless it is compact.
pub struct Table {
    pub caption: Option<String>,
    pub label: Option<String>,
    pub columns: Vec<Column>,
    pub rows: Vec<Vec<Cell>>,
    pub footer: Option<Vec<Cell>>,
    pub compact: bool,
}

pub fn table<C: Into<Column>>(columns: impl IntoIterator<Item = C>) -> Table {
    Table {
        caption: None,
        label: None,
        columns: columns.into_iter().map(Into::into).collect(),
        rows: Vec::new(),
        footer: None,
        compact: false,
    }
}

impl Table {
    #[must_use]
    pub fn caption(mut self, caption: impl Into<String>) -> Self {
        self.caption = Some(caption.into());
        self
    }
    /// The name of a table under a heading that already says what it is.
    #[must_use]
    pub fn label(mut self, label: impl Into<String>) -> Self {
        self.label = Some(label.into());
        self
    }
    #[must_use]
    pub fn row(mut self, row: Vec<Cell>) -> Self {
        self.rows.push(row);
        self
    }
    #[must_use]
    pub fn rows(mut self, rows: impl IntoIterator<Item = Vec<Cell>>) -> Self {
        self.rows.extend(rows);
        self
    }
    #[must_use]
    pub fn footer(mut self, row: Vec<Cell>) -> Self {
        self.footer = Some(row);
        self
    }
    /// Keeps its columns on a phone, for two or three short ones.
    #[must_use]
    pub fn compact(mut self) -> Self {
        self.compact = true;
        self
    }

    fn class(column: &Column) -> Option<&'static str> {
        match (column.num, column.fit) {
            (true, _) => Some("num"),
            (_, true) => Some("fit"),
            _ => None,
        }
    }

    /// The heading a cell repeats where the table is read downwards, on a phone.
    fn heading(&self, index: usize) -> Option<&str> {
        let column = self.columns.get(index).filter(|_| index > 0)?;
        Some(column.label.as_str()).filter(|label| !label.is_empty())
    }
}

impl ToHtml for Table {
    fn append_html_to(&self, out: &mut maud::Output) {
        let req = Req::current();
        let label = self.label.as_ref().or(self.caption.as_ref());
        out.push(html! {
            div.table.stacked[!self.compact] tabindex="0" role="region"
                aria-label=(label.map_or("Tabla", String::as_str)) {
                table {
                    @if let Some(caption) = &self.caption { caption { (caption) } }
                    thead { tr {
                        @for column in &self.columns {
                            // A column of buttons has no name, and an empty heading confuses.
                            @if column.label.is_empty() { td {} } @else {
                                th scope="col" class=[Self::class(column)] {
                                    @match (&column.sort, &req) {
                                        (Some(sort), Some(req)) => {
                                            a href=(req.with_param("orden", Some(sort))) { (column.label) }
                                        }
                                        _ => (column.label),
                                    }
                                }
                            }
                        }
                    } }
                    tbody {
                        @for row in &self.rows { tr {
                            @for (index, cell) in row.iter().enumerate() {
                                td class=[self.columns.get(index).and_then(Self::class)]
                                    data-label=[self.heading(index)] { (cell.0) }
                            }
                        } }
                    }
                    @if let Some(footer) = &self.footer {
                        tfoot { tr {
                            @for (index, cell) in footer.iter().enumerate() {
                                td class=[self.columns.get(index).and_then(Self::class)]
                                    data-label=[self.heading(index)] { (cell.0) }
                            }
                        } }
                    }
                }
            }
        });
    }
}

/// Named values in columns.
pub fn facts(rows: impl IntoIterator<Item = (&'static str, Html)>) -> Html {
    html! {
        dl.facts { @for (name, value) in rows { div { dt { (name) } dd { (value) } } } }
    }
}

/// Named values, one per line. Better for long text.
pub fn facts_lines<K: ToHtml>(rows: impl IntoIterator<Item = (K, Html)>) -> Html {
    html! {
        dl.facts.lines { @for (name, value) in rows { div { dt { (name) } dd { (value) } } } }
    }
}

/// A few numbers that matter, with what they count.
pub fn figures<K: ToHtml, V: ToHtml>(rows: impl IntoIterator<Item = (V, K)>) -> Html {
    html! {
        dl.figures { @for (value, name) in rows { div { dt { (name) } dd { (value) } } } }
    }
}

/// Moves through a cursor listing, keeping every filter.
pub fn pager(next: Option<&str>) -> Html {
    let Some(req) = Req::current() else { return html! {} };
    let paged = url::form_urlencoded::parse(req.query.as_bytes()).any(|(name, _)| name == "cursor");
    if next.is_none() && !paged {
        return html! {};
    }
    html! {
        nav.pager aria-label="Páginas" {
            @if paged { a.btn.small href=(req.with_param("cursor", None)) { "Volver al inicio" } }
            @else { span {} }
            @if let Some(next) = next {
                a.btn.small href=(req.with_param("cursor", Some(next))) rel="next" { "Ver más" }
            }
        }
    }
}

/// Moves through numbered pages. `page` starts at 1.
pub fn pager_for(page: usize, pages: usize) -> Html {
    let Some(req) = Req::current().filter(|_| pages > 1) else { return html! {} };
    let link =
        |page: usize| req.with_param("pagina", (page > 1).then(|| page.to_string()).as_deref());
    html! {
        nav.pager aria-label="Páginas" {
            @if page > 1 { a.btn.small href=(link(page - 1)) rel="prev" { "Anterior" } }
            @else { span {} }
            span.muted { "Página " (page) " de " (traza_kit::fmt::int(pages as i64)) }
            @if page < pages { a.btn.small href=(link(page + 1)) rel="next" { "Siguiente" } }
            @else { span {} }
        }
    }
}
