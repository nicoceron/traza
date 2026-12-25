//! Public bodies that report their accounts: which number each one has, its tax number and where
//! it is. The Contaduría gives those numbers.

use std::collections::{BTreeMap, HashMap};

use futures::future::try_join_all;
use traza_kit::{Result, nit, text::fold};
use traza_market::portal;
use traza_net::{
    Evidence, Rec,
    lake::{Select, Term, eq, one_of},
};
use traza_territory::places::{self, Level, Place};
use traza_web::App;

use crate::{
    body,
    history::{ALL, Report},
    money::{Amounts, Budget},
    words::named,
};

/// The list changes twice a year.
const DAY: u64 = 86_400;
/// Bodies in one question, so that its address is not too long, and questions for one page.
const TOGETHER: usize = 150;
const QUESTIONS: usize = 6;

#[derive(Debug, Clone)]
pub struct Body {
    pub code: String,
    pub name: String,
    pub nit: Option<String>,
    /// Municipality where it has its seat.
    pub seat: Option<&'static Place>,
}

pub struct Registry {
    bodies: BTreeMap<String, Body>,
    pub evidence: Evidence,
}

impl Registry {
    pub async fn read(app: &App) -> Result<Self> {
        let columns = ["id_entidad", "razon_social", "nit", "ciudad", "departamento"];
        let select = Select::from(portal::BODIES)
            .columns(columns)
            .field(Term::Max("a_o".into()), "ultimo")
            .group(columns)
            .limit(50_000)
            .fresh(DAY);
        let rows = portal::read(app, &select).await?;
        let mut newest: HashMap<String, (i64, Body)> = HashMap::new();
        for row in &rows.rows {
            let Some(found) = Body::read(row) else { continue };
            let year = row.integer("ultimo").unwrap_or_default();
            if newest.get(&found.code).is_none_or(|(known, _)| *known < year) {
                newest.insert(found.code.clone(), (year, found));
            }
        }
        let bodies = newest.into_iter().map(|(code, (_, body))| (code, body)).collect();
        Ok(Self { bodies, evidence: rows.evidence })
    }

    pub fn get(&self, code: &str) -> Option<&Body> {
        self.bodies.get(code)
    }

    /// The body with a tax number. A municipality shares its own with its council and its schools,
    /// so the government of a place goes before the rest.
    pub fn with_nit(&self, nit: &str) -> Option<&Body> {
        let same = self.bodies.values().filter(|body| body.nit.as_deref() == Some(nit));
        same.min_by_key(|found| body::place(&found.code).is_none())
    }

    /// Bodies with their seat in a municipality, besides its own government.
    pub fn around(&self, place: &Place) -> Vec<&Body> {
        let seated = |found: &&Body| {
            found.seat.is_some_and(|seat| seat.code == place.code)
                && body::place(&found.code).is_none()
        };
        self.bodies.values().filter(seated).collect()
    }
}

impl Body {
    fn read(row: &Rec) -> Option<Self> {
        let code = row.integer("id_entidad").map(|code| code.to_string());
        let code = code.or_else(|| row.string("id_entidad"))?;
        // The check digit comes after a colon.
        let nit = row.text("nit").and_then(|text| nit::company(text.split(':').next()?));
        let seat = row.known("ciudad").and_then(|city| seat(city, row.known("departamento")));
        Some(Self { code, name: named(row.known("razon_social")?), nit, seat })
    }

    pub fn href(&self) -> String {
        body::place(&self.code)
            .map_or_else(|| format!("/markets/dinero/entidades/{}", self.code), body::href)
    }
}

/// `MEDELLIN - ANTIOQUIA`, `Medellín` or `BOGOTA, D.C.`
fn seat(city: &str, department: Option<&str>) -> Option<&'static Place> {
    let name = city.split(" - ").next()?.trim();
    if fold(name).starts_with("bogota") {
        return places::get("11001");
    }
    let department = department.and_then(|name| places::named(Level::Department, name, None));
    places::named(Level::Municipality, name, department.map(|place| place.code))
}

/// What some bodies committed and paid of the budget of the year, largest first.
pub async fn totals(
    app: &App,
    bodies: Vec<Body>,
    report: &Report,
) -> Result<(Vec<(Body, Amounts)>, Vec<Evidence>)> {
    let columns = ["codigo_entidad", Budget::COLUMNS[0], Budget::COLUMNS[1]];
    let ask = |together: &[Body]| {
        Amounts::ask(Select::from(portal::SPENDING).columns(columns))
            .filter(eq("cuenta", ALL))
            .filter(eq("periodo", &report.written))
            .filter(one_of("codigo_entidad", together.iter().map(|body| body.code.as_str())))
            .group(columns)
            .limit(5000)
            .fresh(portal::FRESH)
    };
    let questions: Vec<Select> = bodies.chunks(TOGETHER).take(QUESTIONS).map(ask).collect();
    let answers = try_join_all(questions.iter().map(|select| portal::read(app, select))).await?;
    let mut amounts: HashMap<String, Amounts> = HashMap::new();
    for row in answers.iter().flat_map(|rows| &rows.rows) {
        if let Some(code) = row.string("codigo_entidad")
            && Budget::read(row) == Budget::This
        {
            *amounts.entry(code).or_default() += Amounts::read(row);
        }
    }
    let found = |body: Body| Some((amounts.get(&body.code).copied()?, body));
    let mut all: Vec<(Amounts, Body)> = bodies.into_iter().filter_map(found).collect();
    all.retain(|(amounts, _)| !amounts.is_zero());
    all.sort_by_key(|(amounts, _)| std::cmp::Reverse(amounts.committed));
    let evidence = answers.into_iter().map(|rows| rows.evidence).collect();
    Ok((all.into_iter().map(|(amounts, body)| (body, amounts)).collect(), evidence))
}
