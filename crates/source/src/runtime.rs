//! How each group of sources is doing in this installation: what it stores, how old it is and
//! what was found the last time somebody compared it.

use serde::Serialize;
use serde_json::{Value, json};
use traza_db::Tx;
use traza_kit::{At, Result, choice, digest, fmt, time};
use traza_net::{
    Access, Lake, Select,
    lake::{ANSWER_BYTES, Manifest},
};

use crate::{
    capability::{DIRECTORY, PROFILES, SCREENING, SURVEYS},
    catalog, check,
    check::Place,
    contract::{self, Contract, Kind},
    decision::{Aspect, Gate, Verdict},
    layer::{self, Edition},
    meaning::{Review, Standing},
    reader::{self, Source, Table},
    usage::{Outcome, Workflow},
    version,
};

/// Days after which a stored table is worth downloading again.
const OLD: i64 = 30;
/// Days after which the directory of companies is worth downloading again.
const OLD_DIRECTORY: i64 = 7;

#[derive(Debug, Clone, Serialize)]
pub struct Limit {
    pub name: &'static str,
    pub value: u64,
    pub unit: &'static str,
}

choice! {
    pub enum Status {
        Running = "running" => "En curso",
        Succeeded = "succeeded" => "Completa",
        Failed = "failed" => "Falló",
    }
}

/// One time the installation read a source.
#[derive(Debug, Clone, Serialize)]
pub struct Run {
    pub run_id: String,
    pub store: &'static str,
    pub started_at: At,
    pub status: Status,
    pub code: Option<String>,
    pub retained_bytes: Option<u64>,
}

/// A description that a group uses, or that talks about one of its sources.
#[derive(Debug, Clone, Serialize)]
pub struct Reference {
    pub mapping_id: String,
    pub contract_sha256: String,
    pub kind: Kind,
    pub status: String,
    pub used: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct Runtime {
    pub capability_id: String,
    /// Whether this installation can answer with it at all.
    pub configured: bool,
    pub sources: Vec<Source>,
    pub budgets: Vec<Limit>,
    pub runs: Vec<Run>,
    /// Other groups that read the same tables.
    pub run_store_shared_with: Vec<String>,
    pub contracts: Vec<Reference>,
    pub gates: Vec<Gate>,
    pub observed_at: At,
    pub index_sha256: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub geo_refresh: Option<Value>,
}

/// What a group has to answer with.
enum Supply {
    /// Tables stored here, one entry per table, and whether the rest can be asked live.
    Tables(Vec<(&'static Table, Option<Manifest>)>),
    Layer(Option<Box<Edition>>),
    /// Comes inside Traza.
    BuiltIn,
    /// Asked for each time.
    Lists,
}

impl Supply {
    fn of(lake: &Lake, id: &str) -> Result<Self> {
        if let Some(name) = catalog::layer_of(id) {
            let edition = layer::in_use(lake, name)?;
            return Ok(Self::Layer(
                edition.filter(|edition| edition.table.is_some()).map(Box::new),
            ));
        }
        Ok(match id {
            SURVEYS | PROFILES => Self::BuiltIn,
            SCREENING => Self::Lists,
            id => Self::Tables(
                reader::tables(id)
                    .iter()
                    .map(|table| {
                        let copy = lake.local(table.dataset)?;
                        Ok((table, copy.map(|copy| copy.manifest.clone())))
                    })
                    .collect::<Result<_>>()?,
            ),
        })
    }

    fn copies(&self) -> Vec<&Manifest> {
        match self {
            Self::Tables(tables) => tables.iter().filter_map(|(_, copy)| copy.as_ref()).collect(),
            Self::Layer(edition) => {
                edition.iter().filter_map(|edition| edition.table.as_ref()).collect()
            }
            Self::BuiltIn | Self::Lists => Vec::new(),
        }
    }

    /// Whether this installation can answer with it at all.
    fn answers(&self, lake: &Lake, runs: &[Run]) -> Result<bool> {
        let live = lake.net().access() != Access::Off;
        Ok(match self {
            Self::Tables(_) => live || !self.copies().is_empty(),
            Self::Layer(edition) => edition.is_some(),
            Self::BuiltIn => true,
            // Sample lists travel with the sample tables.
            Self::Lists => {
                live || !runs.is_empty()
                    || lake.downloaded()?.iter().any(|copy| copy.manifest.sample)
            }
        })
    }

    /// Tables that only the portal has.
    fn remote(&self) -> usize {
        match self {
            Self::Tables(tables) => tables.iter().filter(|(_, copy)| copy.is_none()).count(),
            _ => 0,
        }
    }
}

choice! {
    /// What a group answers with in this installation.
    pub enum Stock {
        Nothing = "nothing" => "Sin datos",
        Sample = "sample" => "Datos de ejemplo",
        Published = "published" => "Datos publicados",
    }
}

/// The same question for people who do not run the sources.
pub fn stock(tx: &Tx, lake: &Lake, id: &str) -> Result<Stock> {
    let supply = Supply::of(lake, id)?;
    if !supply.answers(lake, &runs(tx, lake, id, &supply)?)? {
        return Ok(Stock::Nothing);
    }
    let sample = supply.copies().iter().any(|copy| copy.sample);
    Ok(if sample { Stock::Sample } else { Stock::Published })
}

/// Looks at one group as it is now.
pub fn runtime(tx: &Tx, lake: &Lake, id: &str) -> Result<Runtime> {
    let supply = Supply::of(lake, id)?;
    let live = lake.net().access() != Access::Off;
    let runs = runs(tx, lake, id, &supply)?;
    let configured = supply.answers(lake, &runs)?;
    let gates = if configured {
        vec![schema(tx, &supply, live)?, freshness(tx, id, &supply, &runs), budget(&supply)]
    } else {
        [Aspect::Schema, Aspect::Freshness, Aspect::Budget]
            .map(|aspect| {
                let detail = "Esta instalación no tiene estos datos.";
                Gate::new(aspect, Verdict::Unknown, "NOT_CONFIGURED", detail)
            })
            .into()
    };
    let mut runtime = Runtime {
        capability_id: id.into(),
        configured,
        sources: sources(id, &supply),
        budgets: limits(id, &supply),
        runs,
        run_store_shared_with: sharing(id),
        contracts: references(id),
        gates,
        observed_at: tx.now(),
        index_sha256: String::new(),
        geo_refresh: refreshes(tx, id, &supply)?,
    };
    let mut value = json!(runtime);
    if let Some(fields) = value.as_object_mut() {
        fields.remove("observed_at");
        fields.remove("index_sha256");
    }
    runtime.index_sha256 = digest(&value);
    Ok(runtime)
}

fn sources(id: &str, supply: &Supply) -> Vec<Source> {
    let mut sources = reader::sources(id);
    if let Supply::Layer(Some(edition)) = supply {
        for source in &mut sources {
            source.version = Some(edition.revision.clone());
        }
    }
    sources
}

/// Limits of each read. They do not change with use.
fn limits(id: &str, supply: &Supply) -> Vec<Limit> {
    let question = Select::from("");
    let mut limits = match supply {
        Supply::Tables(_) => vec![
            Limit { name: "max_response_bytes", value: ANSWER_BYTES as u64, unit: "bytes" },
            Limit { name: "source_timeout", value: question.timeout, unit: "seconds" },
            Limit { name: "retention_seconds", value: question.fresh, unit: "seconds" },
        ],
        _ => Vec::new(),
    };
    if id == DIRECTORY {
        limits.push(Limit { name: "max_rows", value: version::ROWS, unit: "rows" });
        limits.push(Limit { name: "max_bytes", value: version::BYTES, unit: "bytes" });
    }
    limits
}

fn sharing(id: &str) -> Vec<String> {
    let mine = reader::tables(id);
    check::GROUPS
        .into_iter()
        .filter(|other| *other != id)
        .filter(|other| {
            reader::tables(other)
                .iter()
                .any(|table| mine.iter().any(|own| own.dataset == table.dataset))
        })
        .map(Into::into)
        .collect()
}

fn references(id: &str) -> Vec<Reference> {
    let identities: Vec<String> = reader::tables(id).iter().map(Table::identity).collect();
    contract::all()
        .iter()
        .filter_map(|contract| {
            let used = contract.used_by.iter().any(|user| user == id);
            (used || identities.contains(&contract.source_identity)).then(|| Reference {
                mapping_id: contract.mapping_id.clone(),
                contract_sha256: contract.contract_sha256.clone(),
                kind: contract.kind,
                status: contract.status.clone(),
                used,
            })
        })
        .take(40)
        .collect()
}

/// The last times the installation read a group: each stored copy, or each check of the lists.
fn runs(tx: &Tx, lake: &Lake, id: &str, supply: &Supply) -> Result<Vec<Run>> {
    let mut runs: Vec<Run> = supply
        .copies()
        .into_iter()
        .map(|copy| Run {
            run_id: format!("{}:{}", copy.dataset, copy.generation),
            store: "tables",
            started_at: copy.finished_at.unwrap_or(copy.started_at),
            status: Status::Succeeded,
            code: None,
            retained_bytes: lake.size(&copy.dataset),
        })
        .collect();
    if id == SCREENING {
        runs = tx.all(
            "SELECT attempt_id, occurred_key, outcome, json_extract(payload_json, '$.error_code')
             FROM usage_attempt WHERE outcome <> ? AND workflow IN (?, ?, ?)
             ORDER BY occurred_key DESC LIMIT 20",
            (Outcome::Refused, Workflow::Batch, Workflow::Watch, Workflow::Interactive),
            |row| {
                let good = matches!(row.get(2)?, Outcome::Completed | Outcome::Reused);
                Ok(Run {
                    run_id: row.get(0)?,
                    store: "usage",
                    started_at: row.get(1)?,
                    status: if good { Status::Succeeded } else { Status::Failed },
                    code: row.get(3)?,
                    retained_bytes: None,
                })
            },
        )?;
    }
    runs.sort_by_key(|run| std::cmp::Reverse(run.started_at));
    runs.truncate(20);
    Ok(runs)
}

/// Whether readers can still work with what the group has.
fn schema(tx: &Tx, supply: &Supply, live: bool) -> Result<Gate> {
    let gate =
        |state, code: &str, detail: String| Ok(Gate::new(Aspect::Schema, state, code, detail));
    match supply {
        Supply::BuiltIn => {
            let detail = "Estos datos vienen dentro de Traza, así que su formato no cambia.";
            gate(Verdict::Passed, "BUILT_IN", detail.into())
        }
        Supply::Lists => {
            let detail = "Cada consulta comprueba que la lista venga completa y bien formada.";
            gate(Verdict::Unknown, "CHECKED_EACH_READ", detail.into())
        }
        Supply::Layer(_) => {
            let detail = "El archivo de la capa está completo y es el que se guardó.";
            gate(Verdict::Passed, "GEO_RETAINED_REVISION_VERIFIED", detail.into())
        }
        Supply::Tables(tables) => {
            for (table, copy) in tables {
                let broken = copy.as_ref().map(|copy| table.compare(&copy.columns).breaking);
                if let Some(change) = broken.as_ref().and_then(|broken| broken.first()) {
                    let detail =
                        format!("{} ya no trae bien la columna {}.", table.role, change.column);
                    return gate(Verdict::Failed, "STORED_SCHEMA_CHANGED", detail);
                }
                let Some(seen) = check::last(tx, table.dataset, Place::Published)? else {
                    continue;
                };
                if let Some(change) = table.compare(&seen.columns).breaking.first() {
                    let (role, column) = (table.role, change.column);
                    let day = time::moment(seen.observed_at);
                    return if copy.is_some() {
                        let detail = format!(
                            "La copia guardada sirve, pero el {day} la fuente ya no publicaba bien \
                             la columna {column} de {role}. La próxima descarga puede fallar."
                        );
                        gate(Verdict::Attention, "PUBLISHED_SCHEMA_CHANGED", detail)
                    } else {
                        let detail = format!(
                            "El {day} la fuente no traía bien la columna {column} de {role}."
                        );
                        gate(Verdict::Failed, "PUBLISHED_SCHEMA_CHANGED", detail)
                    };
                }
            }
            let copies = supply.copies().len();
            if copies == tables.len() {
                let detail = "Las tablas guardadas tienen todas las columnas que Traza usa.";
                return gate(Verdict::Passed, "LAST_RUN_ACCEPTED", detail.into());
            }
            let checked = tables
                .iter()
                .map(|(table, _)| check::last(tx, table.dataset, Place::Published))
                .collect::<Result<Option<Vec<_>>>>()?;
            if let Some(first) =
                checked.and_then(|seen| seen.iter().map(|seen| seen.observed_at).min())
            {
                let detail = format!(
                    "La fuente tenía todas las columnas que Traza usa el {}.",
                    time::moment(first)
                );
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
    }
}

/// How old what people read is.
fn freshness(tx: &Tx, id: &str, supply: &Supply, runs: &[Run]) -> Gate {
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

fn budget(supply: &Supply) -> Gate {
    let (code, detail) = if matches!(supply, Supply::Lists) || supply.remote() > 0 {
        let detail = "Cada consulta en vivo tiene un tamaño y un tiempo máximos.";
        ("PER_RUN_BOUNDS_ONLY", detail)
    } else {
        ("LOCAL_RETAINED_READ", "Se lee de esta instalación, sin consultar la fuente.")
    };
    Gate::new(Aspect::Budget, Verdict::Unknown, code, detail)
}

/// Which edition of a layer is in use and the last attempts to replace it.
fn refreshes(tx: &Tx, id: &str, supply: &Supply) -> Result<Option<Value>> {
    let Some(layer) = catalog::layer_of(id) else { return Ok(None) };
    let accepted = match supply {
        Supply::Layer(Some(edition)) => json!({
            "layer_id": layer,
            "revision_id": edition.revision,
            "manifest_sha256": edition.manifest_sha256,
        }),
        _ => Value::Null,
    };
    // The slice of maps keeps this trail. An installation without it has none to show.
    let kept = tx.exists("SELECT 1 FROM sqlite_master WHERE name = 'geo_refresh'", [])?;
    let attempts: Vec<Value> = if kept {
        tx.docs(
            "SELECT payload_json FROM geo_refresh WHERE layer_id = ? ORDER BY sequence DESC LIMIT 20",
            [layer],
        )?
    } else {
        Vec::new()
    };
    Ok(Some(json!({"accepted": accepted, "attempts": attempts})))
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
