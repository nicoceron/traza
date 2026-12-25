//! One public project: what a body spent on it, year by year, and with which companies.

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use traza_access::plan::{self, Product};
use traza_kit::{
    Error, Result, fmt,
    text::{capital, excerpt},
};
use traza_market::{
    files as sheets,
    parts::{EXTRA, MAIN, outside, page_of, sourced, unread_part, within},
};
use traza_net::Evidence;
use traza_web::{
    App, Caller, Html, Out, Page, Path, Query, Response, Routes, html,
    ui::{self, Column, cell, num},
};

use super::{Address, Row, body::Subject, closed, files, legend, money, page};
use crate::{
    detail::{Detail, Share},
    money::{Amounts, Budget},
    period::Cut,
    projects::{self, Contract, Project},
    words::{written, written_in},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/markets/{code}/dinero/{project}", of_place)
        .page("/markets/{code}/dinero/{project}/archivo", place_file)
        .page("/markets/dinero/entidades/{number}/{project}", of_body)
        .page("/markets/dinero/entidades/{number}/{project}/archivo", body_file)
}

/// Numbers of projects have between eight and twenty digits.
fn number(text: &str) -> Result<&str> {
    let right = (6..=20).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_alphanumeric());
    right.then_some(text).ok_or_else(|| {
        Error::missing("PROJECT_NOT_FOUND", "Ese número no es de un proyecto de inversión pública.")
    })
}

async fn of_place(
    caller: Caller,
    Path((code, project)): Path<(String, String)>,
    Query(address): Query<Address>,
) -> Out<Page> {
    caller.require("geography:read")?;
    Ok(shown(&caller, &Subject::place(&code)?, number(&project)?, &address).await?)
}

async fn of_body(
    caller: Caller,
    Path((body, project)): Path<(String, String)>,
    Query(address): Query<Address>,
) -> Out<Page> {
    caller.require("geography:read")?;
    let subject = Subject::body(&caller, &body).await?;
    Ok(shown(&caller, &subject, number(&project)?, &address).await?)
}

async fn place_file(
    caller: Caller,
    Path((code, project)): Path<(String, String)>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    let _ = Subject::place(&code)?;
    Ok(files::contracts(&caller, number(&project)?, &address).await?)
}

async fn body_file(
    caller: Caller,
    Path((_, project)): Path<(String, String)>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    Ok(files::contracts(&caller, number(&project)?, &address).await?)
}

/// What a body spent on a project until the last report of each year.
struct Spent {
    years: Vec<(Cut, Amounts)>,
    /// What the project produces, in the last of them.
    products: Vec<Share>,
    evidence: Evidence,
}

async fn shown(
    caller: &Caller,
    subject: &Subject,
    number: &str,
    address: &Address,
) -> Result<Page> {
    let name = subject.name(None);
    let crumbs = |page: Page| page.crumb(subject.href(), format!("En qué gasta {name}"));
    if !plan::opens(caller, Product::Place) {
        let page = crumbs(page(format!("Proyecto {number}")));
        return Ok(page.body(closed("Los proyectos y sus contratos vienen con un plan")));
    }
    let own = || (caller.app.clone(), number.to_owned());
    let ((a, m), (b, n), (c, o)) = (own(), own(), own());
    let code = subject.code.clone();
    let (spent, named, contracts) = tokio::join!(
        within(MAIN, async move { Spent::read(&a, &code, &m).await }),
        within(EXTRA, async move { projects::named(&b, &[n]).await }),
        within(MAIN, async move { projects::contracts(&c, &o).await }),
    );
    let project = named.as_ref().ok().and_then(|(named, _)| named.get(number));
    let town = subject.town().map(|place| place.name.as_str());
    let title = project.map(|project| written_in(&project.name, town));
    let title = title.unwrap_or_else(|| format!("Proyecto {number}"));
    let evidence = spent.iter().map(|spent| &spent.evidence);
    let evidence = evidence.chain(named.iter().map(|(_, evidence)| evidence));
    let evidence = evidence.chain(contracts.iter().map(|(_, evidence)| evidence));
    let body = html! {
        div.stack.sections {
            (about(number, project))
            (money_of(&spent, &name))
            (contracted(&contracts, address))
        }
    };
    let page = crumbs(page(title)).lead(format!("Proyecto de inversión de {name}."));
    Ok(sourced(page, caller.get(), evidence, body))
}

impl Spent {
    async fn read(app: &App, code: &str, project: &str) -> Result<Self> {
        let (cuts, evidence) = Detail::of_project(app, code, project).await?;
        // A later report of the same year has everything that the earlier ones had.
        let mut years: BTreeMap<i32, (Cut, Amounts)> = BTreeMap::new();
        for (cut, detail) in &cuts {
            years.insert(cut.year, (*cut, detail.sum(Budget::This)));
        }
        let products = cuts.last().map(|(_, detail)| detail.products("")).unwrap_or_default();
        Ok(Self { years: years.into_values().rev().collect(), products, evidence })
    }
}

fn about(number: &str, project: Option<&Project>) -> Html {
    let mut facts = vec![("Número", html! { (number) })];
    if let Some(project) = project {
        if let Some(state) = &project.state {
            facts.push(("Estado", html! { (written(state)) }));
        }
        if let Some(horizon) = &project.horizon {
            facts.push(("Años", html! { (years_of(horizon)) }));
        }
    }
    ui::facts(facts)
}

/// `2024-2027` as `2024 a 2027`.
fn years_of(text: &str) -> String {
    let years: Vec<&str> =
        text.split(|c: char| !c.is_ascii_digit()).filter(|part| part.len() == 4).collect();
    match years[..] {
        [first, last] if first != last => format!("{first} a {last}"),
        [only] | [only, _] => only.to_owned(),
        _ => text.to_owned(),
    }
}

fn money_of(spent: &Result<Spent>, name: &str) -> Html {
    let spent = match spent {
        Ok(spent) => spent,
        Err(error) => {
            return html! {
                section { h2 { "Lo que ha gastado" } (unread_part(error, "las cuentas del proyecto")) }
            };
        }
    };
    if spent.years.is_empty() {
        return html! {
            section { h2 { "Lo que ha gastado" } p { (name) " no reporta gastos con este número de proyecto." } }
        };
    }
    let rows: Vec<Row> = spent
        .years
        .iter()
        .map(|(cut, amounts)| {
            let note = (!cut.whole_year()).then(|| cut.label());
            Row::new(cut.year.to_string(), *amounts).note(note)
        })
        .collect();
    let products: Vec<Row> = spent.products.iter().map(Row::from).collect();
    html! {
        section {
            h2 { "Lo que ha gastado" }
            (legend())
            (money("Año", "Gasto del proyecto por año", &rows))
        }
        @if !products.is_empty() {
            section {
                h2 { "Qué paga" }
                (money("Producto", "Productos del proyecto", &products))
            }
        }
    }
}

fn contracted(contracts: &Result<(Vec<Contract>, Evidence)>, address: &Address) -> Html {
    let contracts = match contracts {
        Ok((contracts, _)) => contracts,
        Err(error) => {
            return html! {
                section { h2 { "Con quién se contrató" } (unread_part(error, "los contratos del proyecto")) }
            };
        }
    };
    if contracts.is_empty() {
        return html! {
            section {
                h2 { "Con quién se contrató" }
                p { "El Departamento Nacional de Planeación no publica contratos con empresas para este proyecto. Puede tenerlos con personas, que Traza no muestra." }
            }
        };
    }
    let (shown, page, pages) = page_of(contracts, address.pagina);
    let value: Decimal =
        contracts.iter().filter(|one| one.stands()).filter_map(|one| one.value).sum();
    let columns = [
        Column::new("Contrato"),
        Column::new("Empresa"),
        Column::num("Valor"),
        Column::fit("Año"),
        Column::fit("Estado"),
    ];
    let rows = shown.iter().map(|contract| {
        vec![
            cell(html! {
                @if let Some(href) = contract.href() { a href=(href) { (contract.reference) } }
                @else if let Some(url) = &contract.url { (outside(url, &contract.reference)) }
                @else { (contract.reference) }
                @if let Some(object) = &contract.object { small { (excerpt(&written(object), 160)) } }
            }),
            cell(html! { a href={ "/suppliers/" (contract.nit) } { (contract.supplier) } }),
            num(contract.value.map(fmt::cop)),
            cell(contract.year.as_deref().unwrap_or_default()),
            cell(contract.state.as_deref().map(|state| capital(&written(state))).unwrap_or_default()),
        ]
    });
    html! {
        section id="contratos" {
            h2 { "Con quién se contrató" }
            p {
                (fmt::count(contracts.len() as u64, "contrato con empresas", "contratos con empresas"))
                @if !value.is_zero() { " por " (fmt::cop_short(value)) ", sin los cancelados" }
                ". Los contratos con personas no se muestran."
            }
            (ui::table(columns).label("Contratos del proyecto").rows(rows))
            (sheets::under(contracts.len(), page, pages))
        }
    }
}
