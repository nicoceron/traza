//! What the page about the money of a body shows of it, one section after another.

use std::collections::HashMap;

use rust_decimal::Decimal;
use traza_kit::{Result, fmt, nit, text::fold};
use traza_market::{
    files as sheets,
    parts::{EXTRA, notice, page_of, unread_part, within},
};
use traza_net::Evidence;
use traza_territory::{
    map,
    places::{Level, Place},
};
use traza_web::{
    App, Caller, Html, Req, html,
    ui::{self, Tone},
};

use super::{
    Address, Row,
    body::{Subject, detail},
    legend, money, percent,
};
use crate::{
    bodies::{self, Body, Registry},
    detail::{Detail, Share},
    history::{FUNCTIONS, History, Report},
    money::{Amounts, Budget},
    projects::{self, Project},
    sectors,
    words::written_in,
};

/// Rows of a table that say most of what there is to say.
const FEW: usize = 8;

pub(super) fn figures(report: &Report) -> Html {
    let this = report.total(Budget::This);
    let mut rows = vec![
        (fmt::cop_short(this.committed), "comprometió"),
        (fmt::cop_short(this.owed), "en bienes y servicios que ya recibió"),
        (fmt::cop_short(this.paid), "pagó"),
    ];
    if let Some(done) = this.done() {
        rows.push((percent(done), "de lo que comprometió ya está pagado"));
    }
    ui::figures(rows)
}

/// What the money is for, which every report says even when its detail is missing.
pub(super) fn functions(report: &Report) -> Html {
    let rows = FUNCTIONS
        .iter()
        .map(|(account, name, note)| Row::new(*name, report.function(account)).note(Some(*note)));
    let mut rows: Vec<Row> = rows.filter(|row| !row.amounts.is_zero()).collect();
    rows.sort_by_key(|row| std::cmp::Reverse(row.amounts.committed));
    if rows.is_empty() {
        return html! {};
    }
    html! {
        section {
            h2 { "Para qué" }
            (legend())
            (money("Para qué", "Para qué es el dinero", &rows))
        }
    }
}

/// Projects by their number, with where their names come from.
type Named = (HashMap<String, Project>, Evidence);
/// Other bodies and what each one reported.
type Around = (Vec<(Body, Amounts)>, Vec<Evidence>);

/// What is read besides the totals. Each one can fail by itself.
pub(super) struct Parts {
    detail: Result<Detail>,
    /// Those of this page. There is nothing to ask when it has no projects.
    named: Option<Result<Named>>,
    around: Option<Result<Around>>,
    /// Name of the place, to write the names of its projects.
    town: Option<&'static str>,
}

impl Parts {
    pub async fn read(
        caller: &Caller,
        subject: &Subject,
        address: &Address,
        report: &Report,
    ) -> Self {
        let around = async {
            let place = subject.place.filter(|place| place.level == Level::Municipality)?;
            let (app, report) = (caller.app.clone(), report.clone());
            Some(within(EXTRA, async move { neighbours(&app, place, &report).await }).await)
        };
        let detail = async {
            let detail = detail(caller, subject, report).await;
            let numbers: Vec<String> = detail
                .iter()
                .flat_map(|detail| {
                    let projects = detail.projects(address.sector.as_deref());
                    let (shown, _, _) = page_of(&projects, address.pagina);
                    shown.iter().map(|share| share.key.clone()).collect::<Vec<_>>()
                })
                .collect();
            if numbers.is_empty() {
                return (detail, None);
            }
            let app = caller.app.clone();
            let named = within(EXTRA, async move { projects::named(&app, &numbers).await }).await;
            (detail, Some(named))
        };
        let (around, (detail, named)) = tokio::join!(around, detail);
        Self { detail, named, around, town: subject.town().map(|place| place.name.as_str()) }
    }

    pub fn evidence(&self) -> impl Iterator<Item = &Evidence> {
        let detail = self.detail.iter().map(|detail| &detail.evidence);
        let named = self.named.iter().flatten().map(|(_, evidence)| evidence);
        let around = self.around.iter().flatten().flat_map(|(_, evidence)| evidence);
        detail.chain(named).chain(around)
    }

    pub fn draw(&self, address: &Address) -> Html {
        let detail = match &self.detail {
            Ok(detail) => detail,
            Err(error) => {
                return html! {
                    section { h2 { "En qué se va" } (unread_part(error, "el detalle de este reporte")) }
                };
            }
        };
        if !detail.has_lines() {
            return html! {
                section {
                    h2 { "En qué se va" }
                    p { "Para este corte la Contraloría solo publica los totales de esta entidad, sin el detalle de cada gasto." }
                }
            };
        }
        let excess = detail.sum(Budget::This).committed - detail.total(Budget::This).committed;
        let far = excess * Decimal::from(20) > detail.total(Budget::This).committed;
        html! {
            @if !detail.adds_up() { (difference(detail)) }
            @if !far {
                (kinds(detail))
                (sectors(detail, address))
                (sources(detail))
                (self.projects(detail, address))
            }
            section {
                h2 { "Todas las cuentas de este reporte" }
                p { "Cada gasto con su cuenta, su sector, la fuente del dinero y su proyecto." }
                (sheets::downloads(detail.lines.len()))
            }
        }
    }

    fn projects(&self, detail: &Detail, address: &Address) -> Html {
        let projects = detail.projects(address.sector.as_deref());
        if projects.is_empty() {
            return html! {};
        }
        let (shown, page, pages) = page_of(&projects, address.pagina);
        let names = self.named.iter().flatten().map(|(names, _)| names).next();
        let here = Req::current().map(|req| req.path.clone()).unwrap_or_default();
        let rows: Vec<Row> = shown
            .iter()
            .map(|share| {
                let project = names.and_then(|names| names.get(&share.key));
                let name = project.map_or_else(
                    || format!("Proyecto {}", share.key),
                    |project| written_in(&project.name, self.town),
                );
                let note = project.map(|project| {
                    fmt::count(project.contracts, "contrato con empresas", "contratos con empresas")
                });
                Row::new(name, share.amounts).href(format!("{here}/{}", share.key)).note(note)
            })
            .collect();
        let (one, many) = match address.sector {
            Some(_) => ("proyecto de este sector recibió", "proyectos de este sector recibieron"),
            None => ("proyecto recibió", "proyectos recibieron"),
        };
        html! {
            section id="proyectos" {
                h2 { "Sus proyectos" }
                p.muted {
                    (fmt::count(projects.len() as u64, one, many))
                    " dinero de este presupuesto. Entra a cada uno para ver con quién se contrató."
                }
                (money("Proyecto", "Proyectos de inversión", &rows))
                (ui::pager_for(page, pages))
                @if let Some(Err(error)) = &self.named {
                    (unread_part(error, "los nombres de los proyectos"))
                }
            }
        }
    }

    /// Hospitals, institutes and companies of the same municipality.
    pub fn around(&self, subject: &Subject) -> Html {
        let Some(place) = subject.place else { return html! {} };
        let found = match &self.around {
            None => return html! {},
            Some(Err(error)) => {
                return html! {
                    section {
                        h2 { "Otras entidades públicas de aquí" }
                        (unread_part(error, "las demás entidades del municipio"))
                    }
                };
            }
            Some(Ok((found, _))) if found.is_empty() => return html! {},
            Some(Ok((found, _))) => found,
        };
        let rows: Vec<Row> = found
            .iter()
            .take(FEW * 2)
            .map(|(body, amounts)| Row::new(body.name.clone(), *amounts).href(body.href()))
            .collect();
        html! {
            section id="entidades" {
                h2 { "Otras entidades públicas de aquí" }
                p.muted {
                    "Tienen su sede en " (place.name) " y llevan su propio presupuesto, que no está en las cifras de arriba."
                    @if found.len() > rows.len() {
                        " Aquí están las " (rows.len()) " más grandes de " (fmt::int(found.len() as u64)) "."
                    }
                }
                (money("Entidad", "Otras entidades públicas", &rows))
            }
        }
    }
}

async fn neighbours(app: &App, place: &Place, report: &Report) -> Result<Around> {
    let registry = Registry::read(app).await?;
    let around: Vec<Body> = registry.around(place).into_iter().cloned().collect();
    if around.is_empty() {
        return Ok((Vec::new(), vec![registry.evidence]));
    }
    let (found, mut evidence) = bodies::totals(app, around, report).await?;
    evidence.push(registry.evidence);
    Ok((found, evidence))
}

/// The expenses do not add up to the total of the same report, and by how much.
fn difference(detail: &Detail) -> Html {
    let (sum, total) = (detail.sum(Budget::This), detail.total(Budget::This));
    let more = sum.committed > total.committed;
    let far = (sum.committed - total.committed) * Decimal::from(20) > total.committed;
    notice(
        Tone::Warn,
        "El detalle no cuadra con el total",
        html! {
            p {
                "La entidad reportó " (fmt::cop_short(total.committed)) " comprometidos, y sus gastos uno por uno suman "
                (fmt::cop_short(sum.committed)) ". "
                @if !detail.evidence.complete { "Tiene más filas de las que Traza puede leer de una vez." }
                @else if far { "Con esa diferencia Traza no reparte el dinero por sectores ni por proyectos. Descarga las filas para revisarlas." }
                @else if more { "Alguna cuenta puede estar repetida en la fuente." }
                @else { "Lo que falta no está en las tablas que siguen." }
            }
        },
    )
}

/// The largest ones, and the rest together.
fn largest(shares: &[Share], rest: impl Fn(usize) -> String) -> Vec<Row> {
    let mut rows: Vec<Row> = shares.iter().take(FEW).map(Row::from).collect();
    let others = shares.get(FEW..).unwrap_or_default();
    match others {
        [] => {}
        [one] => rows.push(Row::from(one)),
        _ => rows.push(Row::new(
            rest(others.len()),
            others.iter().map(|share| share.amounts).sum::<Amounts>(),
        )),
    }
    rows
}

fn kinds(detail: &Detail) -> Html {
    let shares = detail.kinds();
    let sections = detail.sections();
    if shares.is_empty() {
        return html! {};
    }
    let rows = largest(&shares, |count| format!("Otras {count} clases de gasto"));
    let inside: Vec<Row> = sections.iter().map(Row::from).collect();
    html! {
        section {
            h2 { "En qué se va" }
            (money("Clase de gasto", "Clases de gasto", &rows))
            @if inside.len() > 1 {
                (ui::more("Ver quién lo gasta por dentro", money("Dependencia", "Dependencias", &inside)))
            }
        }
    }
}

fn sectors(detail: &Detail, address: &Address) -> Html {
    let shares = detail.sectors();
    if shares.is_empty() {
        return html! {};
    }
    let Some(req) = Req::current() else { return html! {} };
    let chosen = address.sector.as_deref().filter(|code| shares.iter().any(|one| one.key == *code));
    if let Some(sector) = chosen {
        let rows = largest(&detail.products(sector), |count| format!("Otros {count} productos"));
        let name = sectors::name(sector);
        return html! {
            section id="inversion" {
                h2 { "Inversión en " (small(&name)) }
                p { a href={ (req.with_param("sector", None)) "#inversion" } { "Ver todos los sectores" } }
                (money("Qué paga", &format!("Productos de {name}"), &rows))
            }
        };
    }
    let rows: Vec<Row> = shares
        .iter()
        .map(|share| {
            let href = format!("{}#inversion", req.with_param("sector", Some(&share.key)));
            Row::from(share).href(href).note(sectors::meaning(&share.key))
        })
        .collect();
    html! {
        section id="inversion" {
            h2 { "Inversión por sector" }
            (money("Sector", "Inversión por sector", &rows))
        }
    }
}

/// A name in the middle of a sentence.
fn small(name: &str) -> String {
    let mut chars = name.chars();
    chars.next().map(|first| first.to_lowercase().chain(chars).collect()).unwrap_or_default()
}

fn sources(detail: &Detail) -> Html {
    let shares = detail.sources();
    if shares.is_empty() {
        return html! {};
    }
    let rows = largest(&shares, |count| format!("Otras {count} fuentes"));
    let transfers = shares.iter().any(|share| fold(&share.name).starts_with("sgp"));
    html! {
        section {
            h2 { "De dónde sale el dinero" }
            @if transfers {
                p.muted { "SGP es el Sistema General de Participaciones, el dinero que la Nación les gira por ley a municipios y departamentos." }
            }
            (money("Fuente", "Fuentes del dinero", &rows))
        }
    }
}

/// The same moment of each year, which says whether it spends more and whether it pays sooner.
pub(super) fn years(history: &History, report: &Report) -> Html {
    let alike = history.alike(report.cut);
    if alike.len() < 2 {
        return html! {};
    }
    let here = Req::current().map(|req| req.path.clone()).unwrap_or_default();
    let rows: Vec<Row> = alike
        .iter()
        .map(|report| {
            let (year, month) = (report.cut.year, report.cut.month);
            Row::new(year.to_string(), report.total(Budget::This))
                .href(format!("{here}?anio={year}&corte={month}"))
        })
        .collect();
    let when = report.cut.title();
    let when = when.strip_suffix(&format!(" de {}", report.cut.year));
    html! {
        section {
            h2 { "Cómo ha cambiado" }
            p.muted {
                @if let Some(when) = when { "Cada año de " (when) ", " } @else { "Cada año completo, " }
                "en pesos de ese año, sin descontar el alza de precios."
            }
            (money("Año", "Los mismos meses de cada año", &rows))
        }
    }
}

/// Where it is and what else there is about it.
pub(super) fn beside(subject: &Subject) -> Html {
    let town = subject.town();
    html! {
        @if let Some(place) = town { (map::locator(place)) }
        section {
            h3 { "Para seguir" }
            ul role="list" .stack.tight {
                @if let Some(place) = subject.place {
                    li { a href=(place.href()) { "Quién vive en " (place.short()) " y de qué vive" } }
                }
                @if let Some(place) = town {
                    @let department = place.department();
                    li { a href={ "/markets/dinero?dep=" (department.code) } { "Comparar los municipios de " (department.short()) } }
                    li { a href={ "/customers?dep=" (department.code) } { "Qué entidades compran en " (department.short()) } }
                }
                @if let Some(nit) = subject.body.as_ref().and_then(|body| body.nit.as_deref()) {
                    li { "NIT " (nit::display(nit)) }
                }
            }
        }
    }
}
