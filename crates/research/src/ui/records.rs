//! The records behind the answers, in a table, in time, on the map and by who buys. The four
//! views show the same results and share their filters.

use std::collections::{BTreeMap, BTreeSet};

use serde::Deserialize;
use traza_kit::{
    Str, choice, fmt,
    text::{capital, excerpt, mentions},
    time, unchecked,
};
use traza_market::names;
use traza_territory::{map, places};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Routes, html, on_paper,
    ui::{self, Cell, Choice, Column, cell},
};

use super::{orders, record_href, sheet::Sheet};
use crate::{
    capability::Want,
    observe::{Draft, FactKind, Kind, Observation},
    plan::Step,
    words,
};

/// Rows of each step before somebody chooses one.
const FEW: usize = 10;
/// Longest description inside a table.
const SHORT: usize = 170;

pub(super) fn routes() -> Routes {
    Routes::new().page("/investigations/{id}/registros", records)
}

choice! {
    enum View {
        Table = "tabla" => "Tabla",
        Time = "tiempo" => "Por fecha",
        Map = "mapa" => "En el mapa",
        Buyers = "compradores" => "Por comprador",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    run: Option<String>,
    ver: Option<View>,
    paso: Option<String>,
    #[serde(default)]
    q: Str<0, 120>,
    /// Department of whoever buys.
    lugar: Option<String>,
}
unchecked!(Asked);

/// What people call a record: what is bought, or its name in the source.
pub fn title(item: &Draft) -> String {
    match item.kind {
        Kind::Purchase => names::sentence(item.value("description").unwrap_or(&item.label)),
        Kind::Candidate | Kind::ListRecord => names::company(&item.label),
        _ => item.label.clone(),
    }
}

async fn records(caller: Caller, Path(id): Path<String>, Query(asked): Query<Asked>) -> Out<Page> {
    let sheet = caller.read(|tx| Sheet::open(tx, &id, asked.run.as_deref()))?;
    let keep = orders::keep(&caller, &sheet, None)?;
    let found: Vec<&Observation> = sheet.records().filter(|item| asked.wants(item)).collect();
    let view = asked.ver.filter(|view| view.shows(&found)).unwrap_or(View::Table);
    let page = Listing { sheet: &sheet, asked: &asked, found: &found, picks: keep.is_some() };
    Ok(sheet.page(html! {
        (sheet.tabs())
        (sheet.warnings())
        @if sheet.records().next().is_none() {
            (ui::empty("Todavía no hay registros", "Ninguna consulta ha encontrado nada que se pueda mostrar.", html! {}))
        } @else {
            (page.filters(view))
            div.stack id="registros" { (page.view(view)) }
            @if let Some(form) = keep { (form) }
        }
    }))
}

impl Asked {
    fn wants(&self, item: &Observation) -> bool {
        let said = || {
            let facts = item.facts.iter().filter_map(words::value).collect::<Vec<_>>().join(" ");
            let who = item.entity.as_ref();
            let number = who.and_then(|who| who.identifier.as_deref()).unwrap_or_default();
            format!("{} {number} {facts}", item.label)
        };
        self.paso.as_ref().is_none_or(|step| item.step_id == *step)
            && self.lugar.as_deref().is_none_or(|place| department(item) == Some(place))
            && (self.q.trim().is_empty() || mentions(&said(), &self.q))
    }
}

fn department(item: &Observation) -> Option<&str> {
    let place = item.geography.as_ref().filter(|_| item.kind == Kind::Purchase)?;
    Some(place.code.as_str())
}

impl View {
    /// Whether some record has what the view needs.
    fn shows(self, found: &[&Observation]) -> bool {
        found.iter().any(|item| match self {
            Self::Table => true,
            Self::Time => item.event_date.is_some(),
            Self::Map => department(item).is_some(),
            Self::Buyers => item.relation.is_some(),
        })
    }
}

struct Listing<'a> {
    sheet: &'a Sheet,
    asked: &'a Asked,
    found: &'a [&'a Observation],
    /// Whether the person can take records to a case.
    picks: bool,
}

impl Listing<'_> {
    fn href(&self, item: &Observation) -> String {
        record_href(&self.sheet.saved.investigation_id, &item.observation_id)
    }

    fn filters(&self, view: View) -> Html {
        let mut steps: Vec<(&str, &str)> = Vec::new();
        let mut places: BTreeSet<&str> = BTreeSet::new();
        for item in self.sheet.records() {
            if !steps.iter().any(|(id, _)| *id == item.step_id) {
                let step = self.sheet.told.as_ref().and_then(|t| t.plan.plan.step(&item.step_id));
                steps.push((&item.step_id, step.map_or(&*item.step_id, |step| &step.title)));
            }
            places.extend(department(item));
        }
        let named = |code: &&str| Some(Choice::new(*code, places::get(code)?.short()));
        let places: Vec<Choice> = places.iter().filter_map(named).collect();
        let action = format!("/investigations/{}/registros", self.sheet.saved.investigation_id);
        ui::swap_form(
            &action,
            "#registros",
            html! {
                @if let Some(run) = &self.asked.run { (ui::hidden("run", run)) }
                @if view != View::Table { (ui::hidden("ver", view)) }
                div.filters {
                    @if steps.len() > 1 {
                        div.wide {
                            (ui::select("paso", "Consulta", ui::choices(steps)).optional()
                                .placeholder("Todas").maybe(self.asked.paso.as_deref()))
                        }
                    }
                    @if places.len() > 1 {
                        (ui::select("lugar", "Departamento de quien compra", places).optional()
                            .placeholder("Todos").maybe(self.asked.lugar.as_deref()))
                    }
                    (ui::search("q", "Que digan").value(&self.asked.q).max(120))
                }
            },
        )
    }

    fn view(&self, view: View) -> Html {
        let views: Vec<_> = View::ALL.iter().filter(|view| view.shows(self.found)).collect();
        let options: Vec<(Option<&str>, String)> = views
            .iter()
            .map(|one| ((**one != View::Table).then(|| one.as_str()), one.label().to_owned()))
            .collect();
        let current = (view != View::Table).then(|| view.as_str());
        let count = fmt::count(self.found.len() as i64, "registro", "registros");
        html! {
            @if self.found.is_empty() {
                (ui::empty("Ningún registro dice eso", "Prueba con otra palabra o quita un filtro.", html! {}))
            } @else {
                h2.sr data-say { (count) }
                @if options.len() > 1 { (ui::chips("ver", current, &options)) }
                @match view {
                    View::Table => (self.tables()),
                    View::Time => (self.timeline()),
                    View::Map => (self.map()),
                    View::Buyers => (self.buyers()),
                }
            }
        }
    }

    /// One table for each step and kind of record.
    fn tables(&self) -> Html {
        let mut groups: Vec<(&str, Kind, Vec<&Observation>)> = Vec::new();
        for item in self.found {
            match groups.last_mut() {
                Some((step, kind, items)) if *step == item.step_id && *kind == item.kind => {
                    items.push(item);
                }
                _ => groups.push((&item.step_id, item.kind, vec![item])),
            }
        }
        // The lists that were asked come mixed with what each one had.
        groups.sort_by_key(|(step, kind, _)| {
            let place = self.found.iter().position(|item| item.step_id == *step);
            (place, *kind == Kind::ListCheck)
        });
        groups.dedup_by(|next, prior| {
            let same = next.0 == prior.0 && next.1 == prior.1;
            if same {
                prior.2.append(&mut next.2);
            }
            same
        });
        html! {
            @for (step, kind, items) in &groups { (self.table(step, *kind, items)) }
        }
    }

    fn table(&self, step: &str, kind: Kind, items: &[&Observation]) -> Html {
        let plan = self.sheet.told.as_ref().map(|told| &told.plan.plan);
        let of_plan = plan.and_then(|plan| plan.step(step));
        let name = of_plan.map_or(step, |step| &step.title);
        let name = if kind == Kind::ListCheck { "Listas que se consultaron" } else { name };
        let all = self.asked.paso.is_some() || on_paper();
        let few = if all { items } else { &items[..items.len().min(FEW)] };
        // A column that no record fills says nothing.
        let fields: Vec<_> = columns(kind)
            .iter()
            .filter_map(|field| {
                let filled = items.iter().find(|item| item.value(field).is_some())?;
                Some((*field, filled.fact(field)?))
            })
            .collect();
        let heads = fields.iter().map(|(_, fact)| match (fact.kind, words::unit(fact)) {
            (FactKind::Number, Some(unit)) => Column::num(format!("{}, {unit}", fact.label)),
            (FactKind::Number, None) => Column::num(&fact.label),
            _ => Column::new(&fact.label),
        });
        let columns = std::iter::once(Column::new(first(kind, of_plan))).chain(heads);
        let rows = few.iter().map(|item| {
            let cells = fields.iter().map(|(field, _)| {
                let value = item.fact(field).and_then(words::bare);
                value.map_or_else(|| cell(html! {}), |text| Cell::from(calm(field, &text)))
            });
            std::iter::once(cell(self.name(item))).chain(cells).collect()
        });
        html! {
            section {
                h2 { (name) }
                (ui::table(columns).label(name).rows(rows))
                @if few.len() < items.len() {
                    p {
                        @let req = traza_web::Req::current();
                        a href=(req.map(|req| req.with_param("paso", Some(step))).unwrap_or_default()) {
                            "Ver los " (fmt::int(items.len() as i64)) " registros"
                        }
                    }
                }
            }
        }
    }

    /// The first cell: the record, its number, and the box that takes it to a case.
    fn name(&self, item: &Observation) -> Html {
        let title = excerpt(&title(item), SHORT);
        let number = match item.kind {
            Kind::Purchase => Some(item.label.as_str()),
            Kind::Candidate => item.entity.as_ref().and_then(|who| who.identifier.as_deref()),
            _ => None,
        };
        let inside = html! {
            a href=(self.href(item)) { (title) }
            @if let Some(number) = number { small { (number) } }
        };
        html! {
            @if self.picks {
                div.option {
                    input type="checkbox" name="dato[]" value=(item.observation_id)
                        form=(orders::KEEP) aria-label={ "Elegir " (title) };
                    div { (inside) }
                }
            } @else { (inside) }
        }
    }

    fn timeline(&self) -> Html {
        let mut dated: Vec<_> =
            self.found.iter().filter_map(|item| Some((item.event_date?, *item))).collect();
        dated.sort_by_key(|(day, _)| std::cmp::Reverse(*day));
        let without = self.found.len() - dated.len();
        html! {
            ol.history {
                @for (day, item) in &dated {
                    li {
                        div { a href=(self.href(item)) { (excerpt(&title(item), SHORT)) } }
                        time datetime=(day) { (time::date(*day)) }
                        @if let Some(who) = &item.entity { div.muted { (names::title(&who.label)) } }
                    }
                }
            }
            (absent(without, "no dice su fecha", "no dicen su fecha"))
        }
    }

    fn map(&self) -> Html {
        let mut counts: BTreeMap<&str, i64> = BTreeMap::new();
        for code in self.found.iter().filter_map(|item| department(item)) {
            *counts.entry(code).or_default() += 1;
        }
        let without = self.found.iter().filter(|item| department(item).is_none()).count();
        let figures: Vec<f64> = counts.values().map(|count| *count as f64).collect();
        let bounds = map::bounds(&figures);
        let req = traza_web::Req::current();
        let only = |code: &str| {
            let address = req.as_ref().map(|req| req.with_param("lugar", Some(code)));
            address.unwrap_or_default()
        };
        let areas: Vec<map::Area> = places::departments()
            .map(|place| {
                let count = counts.get(place.code).copied();
                let said =
                    count.map_or("Ninguno".into(), |n| fmt::count(n, "registro", "registros"));
                map::Area {
                    code: place.code,
                    href: count.map(|_| only(place.code)),
                    tip: format!("{said}|{}", place.short()),
                    fill: count.map_or(map::Fill::Nothing, |count| {
                        map::Fill::Step(map::shade(&bounds, count as f64))
                    }),
                }
            })
            .collect();
        let most = figures.iter().copied().fold(1.0, f64::max);
        let mut rows: Vec<_> = counts
            .iter()
            .filter_map(|(code, count)| Some((places::get(code)?.short(), *code, *count)))
            .collect();
        rows.sort_by(|a, b| b.2.cmp(&a.2).then(a.0.cmp(b.0)));
        let rows: Vec<_> = rows
            .into_iter()
            .map(|(name, code, count)| {
                let share = count as f64 / most * 100.0;
                (name.to_owned(), Some(only(code)), share, fmt::int(count))
            })
            .collect();
        html! {
            div.cols {
                div style="max-width:32rem" { (map::shaded(&areas)) p.muted { (map::CREDIT) } }
                div.stack.tight {
                    h3 { "Registros por departamento de quien compra" }
                    (ui::figure_list(&rows))
                    (absent(without, "no dice de qué departamento es", "no dicen de qué departamento son"))
                }
            }
        }
    }

    /// Who buys in each record. The source says it in the same row, so nothing is inferred.
    fn buyers(&self) -> Html {
        let mut groups: BTreeMap<&str, (&str, Vec<&Observation>)> = BTreeMap::new();
        for item in self.found {
            let Some(relation) = &item.relation else { continue };
            let group = groups.entry(&relation.source_key);
            group.or_insert((&relation.source_label, Vec::new())).1.push(item);
        }
        let without = self.found.iter().filter(|item| item.relation.is_none()).count();
        let mut groups: Vec<_> = groups.into_values().collect();
        groups.sort_by(|a, b| b.1.len().cmp(&a.1.len()).then(a.0.cmp(b.0)));
        html! {
            @for (name, items) in &groups {
                section {
                    h3 { (names::title(name)) }
                    ul {
                        @for item in items {
                            li { a href=(self.href(item)) { (excerpt(&title(item), SHORT)) } " " small { (item.label) } }
                        }
                    }
                }
            }
            (absent(without, "no es una compra", "no son compras"))
        }
    }
}

/// How many records a view leaves out, and why.
fn absent(count: usize, one: &str, many: &str) -> Html {
    let verb = if count == 1 { one } else { many };
    html! {
        @if count > 0 {
            p { (fmt::count(count as i64, "registro", "registros")) " " (verb) " y " (if count == 1 { "queda" } else { "quedan" }) " fuera de esta vista." }
        }
    }
}

/// What the first column of a table names.
fn first(kind: Kind, step: Option<&Step>) -> &'static str {
    match kind {
        Kind::Candidate => "Empresa",
        Kind::ListCheck => "Lista",
        Kind::Purchase => "Qué se compra",
        Kind::Indicator => "Cifra",
        Kind::Group | Kind::Comparison => {
            match step.and_then(|step| Want::of_recipe(step.text("recipe_id")?)) {
                Some(Want::Crops) => "Cultivo",
                Some(Want::Tourism) => "Tipo de prestador",
                Some(Want::Methods) => "Forma de contratar",
                Some(Want::Sectors) => "Sector",
                _ => "Tipo de contrato",
            }
        }
        _ => "Registro",
    }
}

/// Facts that a table shows of each kind of record, after its name.
const fn columns(kind: Kind) -> &'static [&'static str] {
    match kind {
        Kind::Candidate => &["place", "registration_status", "source_years", "source_ids"],
        Kind::ListRecord => &["list", "method", "programs", "listed_on"],
        Kind::ListCheck => &["status", "candidate_count", "primary_checked", "source_updated_at"],
        Kind::Purchase => &["buyer_name", "source_status", "reference_date", "value_cop"],
        Kind::Group => &["value", "prior_value", "value_cop", "harvested_hectares", "yield_t_ha"],
        Kind::Indicator => &["value", "geography", "year", "population"],
        Kind::Comparison => &["left_value", "right_value"],
        _ => &[],
    }
}

/// Names that a source writes in capitals, as people write them.
fn calm(field: &str, text: &str) -> String {
    match field {
        "buyer_name" => names::title(text),
        "source_status" | "registration_status" => capital(&names::sentence(text)),
        // A list names its reason with a code or with a sentence.
        "programs" if text.contains(' ') => names::sentence(text),
        _ => text.to_owned(),
    }
}
