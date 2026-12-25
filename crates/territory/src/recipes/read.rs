//! Reads an answer: the one kept today, a new one from the source, or the last good copy.

use traza_db::{Actor, Tx};
use traza_kit::{At, Error, Result, canonical, digest, sha256};
use traza_net::{Evidence, Lake, Rows, Select, Via};
use traza_web::App;

use super::{
    Answer, Delivery, FRESH, Receipt, Recipe, Record, VERSION, YEARS, answer::Department, context,
    department_name, recipe, rows,
};
use crate::places::{self, Level, Place};

/// Seconds an old copy is still better than nothing when the source fails.
const OLDEST: i64 = 48 * 3_600;

struct Asked {
    recipe: &'static Recipe,
    place: &'static Place,
    year: i32,
}

/// Answers one of the reviewed questions for a department and a year.
pub async fn read(app: &App, recipe_id: &str, department: &str, year: i32) -> Result<Answer> {
    let asked = recipe(recipe_id)
        .zip(places::get(department).filter(|place| place.code == department))
        .filter(|(_, place)| place.level == Level::Department && YEARS.contains(&year))
        .map(|(recipe, place)| Asked { recipe, place, year })
        .ok_or_else(|| {
            Error::invalid(
                "DECISION_PARAMETERS_INVALID",
                "Elige una de las preguntas, un departamento y un año entre 2022 y 2025.",
            )
        })?;
    let queries = [year - 1, year].map(|period| (period, asked.recipe.query(asked.place, period)));
    let lake = app.get::<Lake>();
    let question = digest(&serde_json::json!({
        "recipe": asked.recipe.described(),
        "department": department,
        "year": year,
        "queries": queries.each_ref().map(|(_, query)| query.soql()),
        // A newer download of the table is another source, so it gets a new answer.
        "copy": lake.local(asked.recipe.dataset)?.map(|table| table.manifest.sha256.clone()),
    }));
    let reader = Actor::system("sector-answers");
    let last = app.db.read(&reader, |tx| latest(tx, &question))?;
    let age = |record: &(At, Record)| (At::now() - record.0).num_seconds();
    if let Some((_, record)) = last.as_ref().filter(|last| age(last) < FRESH as i64) {
        return Ok(asked.deliver(record.clone(), Delivery::Reused, None));
    }
    match asked.ask(lake, &queries, &question).await {
        Ok((record, via)) => {
            app.db.write(&reader, |tx| keep(tx, &question, &record))?;
            let delivery = if via == Via::Stale { Delivery::Stale } else { Delivery::Fetched };
            let error = (via == Via::Stale).then(|| "SOURCE_UNAVAILABLE".to_owned());
            Ok(asked.deliver(record, delivery, error))
        }
        Err(error) if error.retryable() => match last.filter(|last| age(last) <= OLDEST) {
            Some((_, record)) => {
                Ok(asked.deliver(record, Delivery::Stale, Some(error.code().to_owned())))
            }
            None if error.is("LIVE_DATA_OFF") => Err(error),
            None => Err(Error::unavailable(
                "DECISION_SOURCE_UNAVAILABLE",
                "La fuente oficial no respondió. Vuelve a intentarlo en unos minutos.",
            )),
        },
        Err(error) => Err(error),
    }
}

impl Asked {
    /// Reads both years. `question` and the instant name the reading.
    async fn ask(
        &self,
        lake: &Lake,
        queries: &[(i32, Select); 2],
        question: &str,
    ) -> Result<(Record, Via)> {
        let (mut all, mut evidence, mut empty) = (Vec::new(), Vec::new(), Vec::new());
        let mut via = Via::Live;
        for (period, query) in queries {
            let answer = lake.select(query).await?;
            if answer.evidence.via == Via::Stale {
                if (At::now() - answer.evidence.fetched_at).num_seconds() > OLDEST {
                    return Err(Error::unavailable(
                        "SOURCE_UNAVAILABLE",
                        "La fuente no respondió.",
                    ));
                }
                via = Via::Stale;
            }
            let found = rows::rows(self.recipe, &answer, *period)?;
            if found.is_empty() {
                empty.push(*period);
            }
            evidence.push(self.receipt(*period, query, &answer, found.len()));
            all.extend(found);
        }
        let now = At::now();
        let record = Record {
            schema_version: VERSION.into(),
            run_id: format!("decision-{}", &digest(&(question, now))[..32]),
            recipe: self.recipe.described(),
            department: Department {
                code: self.place.code.into(),
                name: department_name(self.place).into(),
            },
            year: self.year,
            comparisons: rows::comparisons(self.recipe, &all, self.year),
            rows: all,
            evidence,
            coverage: "bounded_source_aggregate_not_universal".into(),
            empty_periods: empty,
            scratch_removed: true,
            created_at: now.to_string(),
        };
        Ok((record, via))
    }

    fn receipt(&self, year: i32, query: &Select, answer: &Rows, groups: usize) -> Receipt {
        let Evidence { sha256: body, fetched_at, .. } = &answer.evidence;
        let written: Vec<_> = answer.rows.iter().map(|row| row.map()).collect();
        Receipt {
            dataset_id: self.recipe.dataset.into(),
            source_url: self.recipe.source_url(),
            query: query.soql(),
            year,
            group_count: groups,
            retrieved_at: fetched_at.to_string(),
            body_sha256: body.clone(),
            size_bytes: canonical(&written).len(),
            revision_id: format!(
                "rev-{}",
                &sha256(format!("{}|{body}", self.recipe.dataset))[..40]
            ),
            manifest_sha256: digest(&answer.evidence),
        }
    }

    fn deliver(&self, record: Record, delivery: Delivery, error: Option<String>) -> Answer {
        Answer {
            retained_result_sha256: digest(&record),
            record,
            cache_status: delivery,
            served_at: At::now(),
            upstream_error: error,
            territory_context: context::context(self.place, self.year),
        }
    }
}

fn latest(tx: &Tx, question: &str) -> Result<Option<(At, Record)>> {
    let sql = "SELECT created_at, payload_json FROM sector_answer WHERE question_sha256 = ?
               ORDER BY created_at DESC LIMIT 1";
    let found =
        tx.one(sql, [question], |row| Ok((row.get::<_, At>(0)?, row.get::<_, String>(1)?)))?;
    found.map(|(at, text)| Ok((at, serde_json::from_str(&text)?))).transpose()
}

fn keep(tx: &Tx, question: &str, record: &Record) -> Result<()> {
    let sql = "INSERT OR IGNORE INTO sector_answer (result_sha256, question_sha256, recipe_id,
               department, year, run_id, payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)";
    let payload = canonical(record);
    let values = (
        sha256(&payload),
        question,
        &record.recipe.recipe_id,
        &record.department.code,
        record.year,
        &record.run_id,
        &payload,
        tx.now(),
    );
    tx.run(sql, values)?;
    Ok(())
}

/// The exact answer a person reviewed, by its digest.
pub fn kept(tx: &Tx, sha256: &str) -> Result<Record> {
    let sql = "SELECT payload_json FROM sector_answer WHERE result_sha256 = ?";
    let text: Option<String> = tx.value(sql, [sha256])?;
    let text = text.ok_or_else(|| {
        Error::missing(
            "DECISION_RESULT_UNAVAILABLE",
            "Esa consulta ya no está guardada. Vuelve a hacerla antes de guardar.",
        )
    })?;
    if traza_kit::sha256(&text) != sha256 {
        return Err(Error::integrity(
            "DECISION_RETAINED_INTEGRITY",
            "La consulta guardada no coincide con lo que revisaste. Vuelve a hacerla.",
        ));
    }
    Ok(serde_json::from_str(&text)?)
}
