//! What leaves with a workspace: its investigations with the records behind them, what the team
//! asked the assistant and the questions in SQL that it saved.

use traza_db::{Names, Tx};
use traza_kit::{Result, text::excerpt, time};
use traza_market::names;
use traza_web::{App, Keeper, Keepsake, Listing};

use crate::{
    agent::store::{self as questions, Listed},
    observe::Observation,
    query::{EXECUTE, saved},
    store,
    ui::{ASK, HERE, record_href, records::title},
    words,
};

/// Read at a time.
const SOME: usize = 100;
/// Longest question that is still a name.
const NAME: usize = 80;

const INVESTIGATION: &[&str] =
    &["Pregunta", "La creó", "Creada el", "Última consulta", "Cómo terminó"];
const RECORD: &[&str] = &[
    "Investigación",
    "Registro",
    "De quién",
    "Identificación",
    "Fecha",
    "Departamento",
    "Lo que dice",
    "Fuente",
    "Enlace",
    "Leído el",
];
const QUESTION: &[&str] = &["Pregunta", "La hizo", "Cuándo", "Cómo terminó", "Respuesta"];
const QUERY: &[&str] = &["Nombre", "Consulta", "Último cambio"];

pub struct Kept;

/// Goes through every record of every investigation.
fn each(tx: &Tx, mut visit: impl FnMut(&str, Observation)) -> Result<()> {
    let sql = "SELECT i.title, o.payload_json FROM investigation_observation o
        JOIN investigation_run r ON r.tenant_id = o.tenant_id AND r.run_id = o.run_id
        JOIN investigation i ON i.tenant_id = r.tenant_id AND i.investigation_id = r.investigation_id
        WHERE o.tenant_id = ? ORDER BY i.created_at DESC, i.investigation_id, r.created_at DESC,
            r.run_id, o.sort_key";
    tx.each(sql, [tx.tenant()?], |row| {
        let record: Observation = serde_json::from_str(&row.get::<_, String>(1)?)?;
        visit(&row.get::<_, String>(0)?, record);
        Ok(true)
    })
}

fn asked(tx: &Tx) -> Result<Vec<Listed>> {
    let (mut all, mut cursor) = (Vec::new(), None);
    loop {
        let page = questions::every(tx, cursor.as_deref(), SOME)?;
        all.extend(page.items);
        if page.next_cursor.is_none() {
            return Ok(all);
        }
        cursor = page.next_cursor;
    }
}

fn investigations(tx: &Tx) -> Result<Vec<store::Listed>> {
    let (mut all, mut cursor) = (Vec::new(), None);
    loop {
        let page = store::list(tx, cursor.as_deref(), SOME)?;
        all.extend(page.items);
        if page.next_cursor.is_none() {
            return Ok(all);
        }
        cursor = page.next_cursor;
    }
}

impl Keeper for Kept {
    fn names(&self, _app: &App, tx: &Tx) -> Result<Vec<Keepsake>> {
        let mut names = Vec::new();
        names.extend(
            investigations(tx)?.into_iter().map(|item| {
                Keepsake::page(format!("{HERE}/{}", item.investigation_id), item.title)
            }),
        );
        each(tx, |_, record| {
            if !record.kind.is_reading() {
                let place = record_href(&record.investigation_id, &record.observation_id);
                names.push(Keepsake::page(place, title(&record)));
            }
        })?;
        names.extend(asked(tx)?.into_iter().map(|item| {
            Keepsake::page(format!("{ASK}/{}", item.agent_run_id), excerpt(&item.question, NAME))
        }));
        Ok(names)
    }

    fn lists(&self, _app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let people = tx.names()?;
        let created = investigations(tx)?;
        let created = created.iter().map(|item| investigation(item, &people)).collect();
        let mut records = Vec::new();
        each(tx, |about, item| {
            if !item.kind.is_reading() {
                records.push(record(about, &item));
            }
        })?;
        let answers = asked(tx)?;
        let answers = answers.iter().map(|item| question(tx, item, &people));
        let answers = answers.collect::<Result<_>>()?;
        let queries = if tx.can(EXECUTE) { saved::list(tx)? } else { Vec::new() };
        let queries = queries
            .into_iter()
            .map(|item| vec![item.title, item.sql, time::moment(item.updated_at)])
            .collect();
        Ok(vec![
            Listing {
                name: "investigaciones",
                one: "investigación",
                columns: INVESTIGATION,
                rows: created,
            },
            Listing {
                name: "registros de investigaciones",
                one: "registro de una investigación",
                columns: RECORD,
                rows: records,
            },
            Listing {
                name: "preguntas al asistente",
                one: "pregunta al asistente",
                columns: QUESTION,
                rows: answers,
            },
            Listing { name: "consultas SQL", one: "consulta SQL", columns: QUERY, rows: queries },
        ])
    }
}

fn investigation(item: &store::Listed, people: &Names) -> Vec<String> {
    let run = item.latest_run.as_ref();
    vec![
        item.title.clone(),
        people.of(&item.created_by).into(),
        time::moment(item.created_at),
        run.map(|run| time::moment(run.created_at)).unwrap_or_default(),
        run.map(|run| run.state.label().to_owned()).unwrap_or_default(),
    ]
}

fn record(about: &str, item: &Observation) -> Vec<String> {
    let who = item.entity.as_ref();
    let facts = item.facts.iter().filter(|fact| !words::technical(&fact.field));
    let facts = facts.filter_map(|fact| Some(format!("{}: {}", fact.label, words::value(fact)?)));
    vec![
        about.into(),
        title(item),
        who.map(|who| names::title(&who.label)).unwrap_or_default(),
        who.and_then(|who| who.identifier.clone()).unwrap_or_default(),
        item.event_date.map(|day| day.to_string()).unwrap_or_default(),
        item.geography.as_ref().map(|place| place.name.clone()).unwrap_or_default(),
        facts.collect::<Vec<_>>().join("\n"),
        words::source(&item.locator.source_id).0,
        item.locator.source_url.clone().unwrap_or_default(),
        time::moment(item.locator.retrieved_at),
    ]
}

fn question(tx: &Tx, item: &Listed, people: &Names) -> Result<Vec<String>> {
    let state = questions::get(tx, &item.agent_run_id)?;
    let answer = state.result.and_then(|result| result.answer_markdown);
    Ok(vec![
        item.question.clone(),
        people.of(&item.principal_id).into(),
        time::moment(item.created_at),
        item.status.label().into(),
        answer.unwrap_or_default(),
    ])
}
