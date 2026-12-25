//! What is looked at in a group before people trust it: its format, how old it is, the limits
//! of each read and what its data means.

use traza_db::Tx;
use traza_kit::{Result, fmt, time};
use traza_net::lake::Manifest;

use crate::{
    capability::DIRECTORY,
    check::{self, Place, Seen},
    contract::{self, Contract},
    decision::{Aspect, Gate, Verdict},
    meaning::{Review, Standing},
    reader::Table,
    runtime::{Run, Runtime, Status, Supply},
};

/// Days after which a stored table is worth downloading again.
const OLD: i64 = 30;
/// Days after which the directory of companies is worth downloading again.
const OLD_DIRECTORY: i64 = 7;

/// Whether readers can still work with what the group has.
pub(crate) fn schema(tx: &Tx, supply: &Supply, live: bool) -> Result<Gate> {
    let (state, code, detail) = match supply {
        Supply::Tables(tables) => return columns(tx, tables, live),
        Supply::BuiltIn => (
            Verdict::Passed,
            "BUILT_IN",
            "Estos datos vienen dentro de Traza, así que su formato no cambia.",
        ),
        Supply::Lists => (
            Verdict::Unknown,
            "CHECKED_EACH_READ",
            "Cada consulta comprueba que la lista venga completa y bien formada.",
        ),
        Supply::Layer(_) => (
            Verdict::Passed,
            "GEO_RETAINED_REVISION_VERIFIED",
            "El archivo de la capa está completo y es el que se guardó.",
        ),
    };
    Ok(Gate::new(Aspect::Schema, state, code, detail))
}

/// Compares the columns that readers need with the stored copies and with what each source
/// published the last time.
fn columns(tx: &Tx, tables: &[(&Table, Option<Manifest>)], live: bool) -> Result<Gate> {
    let gate =
        |state, code: &str, detail: String| Ok(Gate::new(Aspect::Schema, state, code, detail));
    let mut days = Vec::new();
    for (table, copy) in tables {
        let published = check::last(tx, table.dataset, Place::Published)?;
        if let Some(broken) = broken(table, copy.as_ref(), published.as_ref()) {
            return Ok(broken);
        }
        days.push(published.map(|seen| seen.observed_at));
    }
    let copies = tables.iter().filter(|(_, copy)| copy.is_some()).count();
    if copies == tables.len() {
        let detail = "Las tablas guardadas tienen todas las columnas que Traza usa.";
        return gate(Verdict::Passed, "LAST_RUN_ACCEPTED", detail.into());
    }
    // One table that nobody looked at leaves the whole group without an answer.
    let all: Option<Vec<_>> = days.into_iter().collect();
    if let Some(first) = all.and_then(|days| days.into_iter().min()) {
        let day = time::moment(first);
        let detail = format!("La fuente tenía todas las columnas que Traza usa el {day}.");
        return gate(Verdict::Passed, "PUBLISHED_SCHEMA_ACCEPTED", detail);
    }
    let detail = match (copies, live) {
        (0, _) => "Se consulta en vivo y nadie ha comprobado su formato todavía.".into(),
        (_, true) => "Una parte está guardada y el resto se consulta en vivo.".into(),
        _ => format!(
            "Esta instalación tiene {} de {}.",
            copies,
            fmt::count(tables.len() as i64, "tabla", "tablas")
        ),
    };
    gate(Verdict::Unknown, "NO_RUNS_RECORDED", detail)
}

/// The first column that a table no longer brings as its readers need it.
fn broken(table: &Table, copy: Option<&Manifest>, published: Option<&Seen>) -> Option<Gate> {
    let gate =
        |state, code: &str, detail: String| Some(Gate::new(Aspect::Schema, state, code, detail));
    let role = table.role;
    let stored = copy.map(|copy| table.compare(&copy.columns).breaking).unwrap_or_default();
    if let Some(change) = stored.first() {
        let detail = format!("{role} ya no trae bien la columna {}.", change.column);
        return gate(Verdict::Failed, "STORED_SCHEMA_CHANGED", detail);
    }
    let published = published?;
    let changes = table.compare(&published.columns).breaking;
    let column = changes.first()?.column;
    let day = time::moment(published.observed_at);
    if copy.is_none() {
        let detail = format!("El {day} la fuente no traía bien la columna {column} de {role}.");
        return gate(Verdict::Failed, "PUBLISHED_SCHEMA_CHANGED", detail);
    }
    let detail = format!(
        "La copia guardada sirve, pero el {day} la fuente ya no publicaba bien la columna \
         {column} de {role}. La próxima descarga puede fallar."
    );
    gate(Verdict::Attention, "PUBLISHED_SCHEMA_CHANGED", detail)
}

/// How old what people read is.
pub(crate) fn freshness(tx: &Tx, id: &str, supply: &Supply, runs: &[Run]) -> Gate {
    let gate =
        |state, code: &str, detail: String| Gate::new(Aspect::Freshness, state, code, detail);
    let copies = supply.copies();
    if copies.iter().any(|copy| copy.sample) {
        let detail = "Son datos de ejemplo, inventados para probar Traza.";
        return gate(Verdict::Attention, "SAMPLE_DATA", detail.into());
    }
    match supply {
        Supply::BuiltIn => {
            let detail = "Cada publicación dice su fecha. Traza no comprueba si el DANE publicó \
                          una más nueva.";
            gate(Verdict::Attention, "RETAINED_EDITION", detail.into())
        }
        Supply::Layer(_) => {
            let period = contract::find(id).map(|contract| contract.reading.time_basis.join(" "));
            let day = copies.first().and_then(|copy| copy.finished_at).map(time::moment);
            let day = day.map(|day| format!(" Se guardó el {day}.")).unwrap_or_default();
            let detail = format!("{}{day}", period.unwrap_or_default());
            gate(Verdict::Unknown, "RETAINED_EDITION", detail.trim().into())
        }
        Supply::Lists => match runs.iter().find(|run| run.status == Status::Succeeded) {
            Some(run) => {
                let detail = format!(
                    "La última verificación completa fue el {}.",
                    time::moment(run.started_at)
                );
                gate(Verdict::Passed, "LAST_RUN_COMPLETED", detail)
            }
            None => {
                let detail = "Todavía no hay una verificación completa.";
                gate(Verdict::Unknown, "NO_ACCEPTED_RUN", detail.into())
            }
        },
        Supply::Tables(_) => {
            let oldest =
                copies.iter().map(|copy| copy.finished_at.unwrap_or(copy.started_at)).min();
            let Some(oldest) = oldest else {
                let detail = "Se consulta en vivo cada vez que alguien pregunta.";
                return gate(Verdict::Passed, "LIVE_READ", detail.into());
            };
            let days = (tx.now() - oldest).num_days();
            let limit = if id == DIRECTORY { OLD_DIRECTORY } else { OLD };
            let detail = format!("La copia más vieja se descargó el {}.", time::moment(oldest));
            if days <= limit {
                gate(Verdict::Passed, "WITHIN_RETENTION", detail)
            } else {
                let detail =
                    format!("{detail} La fuente pudo publicar datos nuevos desde entonces.");
                gate(Verdict::Attention, "OLDER_THAN_RETENTION", detail)
            }
        }
    }
}

pub(crate) fn budget(supply: &Supply) -> Gate {
    let (code, detail) = if matches!(supply, Supply::Lists) || supply.remote() > 0 {
        let detail = "Cada consulta en vivo tiene un tamaño y un tiempo máximos.";
        ("PER_RUN_BOUNDS_ONLY", detail)
    } else {
        ("LOCAL_RETAINED_READ", "Se lee de esta instalación, sin consultar la fuente.")
    };
    Gate::new(Aspect::Budget, Verdict::Unknown, code, detail)
}

/// Whether people agreed on what the data of a group means.
pub fn meaning(runtime: Option<&Runtime>, reviews: &[Review]) -> Gate {
    let gate = |state, code: &str, detail: &str| Gate::new(Aspect::Meaning, state, code, detail);
    let Some(runtime) = runtime else {
        let detail = "No se pudo leer el estado de esta fuente.";
        return gate(Verdict::Unknown, "SOURCE_INDEX_UNAVAILABLE", detail);
    };
    let used: Vec<(&'static Contract, Standing)> = runtime
        .contracts
        .iter()
        .filter(|reference| reference.used)
        .filter_map(|reference| contract::find(&reference.mapping_id))
        .map(|contract| {
            let review = reviews.iter().find(|review| review.mapping_id == contract.mapping_id);
            (contract, Standing::of(contract, review))
        })
        .collect();
    let any = |standing| used.iter().any(|(_, found)| *found == standing);
    if used.is_empty() {
        let detail = "Nadie ha escrito qué significan estos datos.";
        gate(Verdict::Attention, "NO_REVIEWED_CONTRACT", detail)
    } else if any(Standing::Rejected) {
        let detail = "Alguien rechazó el significado de uno de sus datos.";
        gate(Verdict::Failed, "MEANING_REJECTED", detail)
    } else if used.iter().any(|(contract, _)| contract.closed()) {
        let detail = "El significado de uno de sus datos tiene dudas sin resolver.";
        gate(Verdict::Failed, "CONTRACT_BLOCKED", detail)
    } else if any(Standing::Stale) {
        let detail = "El significado de uno de sus datos cambió después de la última revisión.";
        gate(Verdict::Attention, "MEANING_CHANGED_SINCE_REVIEW", detail)
    } else if any(Standing::Undecided) {
        let detail = "El significado está escrito y falta que alguien lo apruebe.";
        gate(Verdict::Attention, "NO_STEWARD_DECISION", detail)
    } else {
        gate(Verdict::Passed, "STEWARD_APPROVED", "Alguien aprobó qué significa cada dato.")
    }
}
