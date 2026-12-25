//! The published search over one phase of public purchases, sealed as evidence.

use chrono::Datelike;
use serde_json::{Value, json};
use traza_cases::buyer::{BuyerScope, Phase, Snapshot};
use traza_db::Actor;
use traza_kit::{At, Check, Error, Result, time};
use traza_net::{
    Lake, Select,
    lake::{eq, gte, has, lt},
};
use traza_web::App;

use super::{records, snapshots};
use crate::portal::{self, publication};

pub struct Found {
    pub snapshot: Snapshot,
    /// `fetched` when the source was asked, `reused` when a recent answer was enough.
    pub cache_state: &'static str,
}

pub fn invalid(reason: &str) -> Error {
    let message = traza_kit::error::explain(reason).unwrap_or("Esa búsqueda no se puede hacer.");
    Error::invalid("BUYER_SCOPE_INVALID", message).with("reason", reason)
}

/// Refuses searches the source cannot answer.
pub fn check(scope: &BuyerScope) -> Result<()> {
    scope.check().map_err(|rule| {
        let error = invalid(rule.code);
        match rule.field {
            Some(field) => error.on(field),
            None => error,
        }
    })?;
    if scope.year > time::today().year() {
        return Err(invalid("BUYER_YEAR_INVALID").on("year"));
    }
    if scope.department.as_deref().is_some_and(|code| crate::places::department(code).is_none()) {
        return Err(invalid("BUYER_DEPARTMENT_INVALID").on("department"));
    }
    Ok(())
}

/// Published records whose description contains the exact phrase.
pub async fn discover(app: &App, scope: &BuyerScope) -> Result<Found> {
    check(scope)?;
    portal::open(app, scope.stage.dataset())?;
    let actor = Actor::system("buyer-discovery");
    let first = BuyerScope { page: None, revision: None, ..scope.clone() };
    let lake = app.get::<Lake>();
    let (known, start) = app.db.read(&actor, |tx| {
        let start = if scope.page.is_some() { snapshots::current(tx, lake, &first)? } else { None };
        Ok((snapshots::current(tx, lake, scope)?, start))
    })?;
    if scope.page.is_some() {
        let same = |first: &Snapshot| {
            first.truncated && Some(first.source_revision.as_str()) == scope.revision.as_deref()
        };
        if !start.as_ref().is_some_and(same) {
            return Err(changed());
        }
    }
    if let Some(snapshot) = known {
        return Ok(Found { snapshot, cache_state: "reused" });
    }
    let (snapshot, sample) = read(app, scope)
        .await
        .map_err(|error| portal::renamed(error, "BUYER_DISCOVERY_DISABLED", "BUYER"))?;
    app.db.write(&actor, |tx| snapshots::save(tx, &snapshot, sample))?;
    Ok(Found { snapshot, cache_state: "fetched" })
}

/// Reads the rows between two looks at the table, so that they belong to one version of it, and
/// says whether they are made up.
async fn read(app: &App, scope: &BuyerScope) -> Result<(Snapshot, bool)> {
    let dataset = scope.stage.dataset();
    let before = publication(app, dataset, 0).await?;
    if scope.revision.as_deref().is_some_and(|revision| revision != before.revision) {
        return Err(changed());
    }
    records::fields(scope.stage).verify(&before)?;
    let select = records::question(scope, &before).fresh(0);
    let answer = portal::read(app, &select).await?;
    if !publication(app, dataset, 0).await?.same(&before) {
        return Err(changed());
    }
    Ok((records::seal(scope.clone(), &before, &select, &answer)?, before.sample))
}

fn changed() -> Error {
    Error::unavailable(
        "BUYER_SOURCE_CHANGED",
        "SECOP II cambió mientras buscabas. Vuelve a la primera página.",
    )
}

/// Hours after which a stored table is too old to suggest anything.
const PREVIEW_HOURS: i64 = 48;

/// Quick matches from the stored copy while a person types. They are a hint, never evidence,
/// and no match says nothing about the source.
pub fn preview(app: &App, stage: Phase, term: &str, year: i32) -> Result<Value> {
    let missing = || Error::unavailable("BUYER_INDEX_UNAVAILABLE", "Índice no disponible.");
    portal::open(app, stage.dataset())?;
    let table = app.get::<Lake>().local(stage.dataset())?.ok_or_else(missing)?;
    let indexed = table.manifest.finished_at.unwrap_or(table.manifest.started_at);
    if (At::now() - indexed).num_hours() >= PREVIEW_HOURS {
        return Err(missing());
    }
    let fields = records::fields(stage);
    let (column, kind) = fields.year;
    let row = if table.manifest.columns.iter().any(|(name, _)| name == ":id") {
        "source_row_id"
    } else {
        "record_id"
    };
    let revision = table.manifest.source_updated_at.map(|at| at.timestamp().to_string());
    let publication = portal::Publication {
        dataset: stage.dataset().to_owned(),
        revision: revision.unwrap_or_else(|| "0".into()),
        updated_at: table.manifest.source_updated_at,
        columns: table.manifest.columns.iter().map(|(n, _)| (n.clone(), String::new())).collect(),
        read_at: indexed,
        sample: table.manifest.sample,
    };
    let year_filter = |select: Select| {
        if kind == "number" {
            return select.filter(eq(column, i64::from(year)));
        }
        let first = |year| chrono::NaiveDate::from_ymd_opt(year, 1, 1).unwrap_or_default();
        select.filter(gte(column, first(year))).filter(lt(column, first(year + 1)))
    };
    let select = year_filter(fields.select(stage, &publication))
        .filter(has(fields.description.0, term))
        .asc(row)
        .limit(10);
    let answer = table.select(&select)?;
    let rows: Vec<Value> = answer
        .rows
        .iter()
        .map(|row| {
            json!({
                "source_row": row.text("source_row_id"),
                "buyer": row.text("buyer_name"),
                "record": row.text("record_id"),
                "description": row.text("description"),
                "published": row.text("reference_date"),
            })
        })
        .collect();
    Ok(json!({
        "version": "buyer-preview/1",
        "stage": stage,
        "year": year,
        "term": term,
        "dataset": stage.dataset(),
        "revision": publication.revision,
        "indexed_at": indexed,
        "rows": rows,
    }))
}
