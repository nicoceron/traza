//! How each group of sources is doing in this installation: what it stores, how old it is and
//! what was found the last time somebody compared it.

use serde::Serialize;
use serde_json::{Value, json};
use traza_db::Tx;
use traza_kit::{At, Result, choice, digest};
use traza_net::{
    Access, Lake, Select,
    lake::{ANSWER_BYTES, Manifest},
};

use crate::{
    aspects,
    capability::{DIRECTORY, PROFILES, SCREENING, SURVEYS},
    catalog, check,
    contract::{self, Kind},
    decision::{Aspect, Gate, Verdict},
    layer::{self, Edition},
    reader::{self, Source, Table},
    usage::{Outcome, Workflow},
    version,
};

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

/// Code of a check that only some lists answered. It counts as failed, because the contract has
/// no word for it.
const INCOMPLETE: &str = "RUN_INCOMPLETE";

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

impl Run {
    /// How it ended, for a person.
    pub fn label(&self) -> &'static str {
        if self.code.as_deref() == Some(INCOMPLETE) { "Incompleta" } else { self.status.label() }
    }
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
pub(crate) enum Supply {
    /// Its tables, with the stored copy of each one. The rest can only be asked live.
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
            // It was here, which is not the same as never having had it.
            if edition.as_ref().is_some_and(|edition| edition.table.is_none()) {
                return Err(layer::damaged());
            }
            return Ok(Self::Layer(edition.map(Box::new)));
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

    pub(crate) fn copies(&self) -> Vec<&Manifest> {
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
    pub(crate) fn remote(&self) -> usize {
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
        /// A copy is here and it cannot be opened.
        Damaged = "damaged" => "Copia dañada",
        Sample = "sample" => "Datos de ejemplo",
        Published = "published" => "Datos publicados",
    }
}

/// The same question for people who do not run the sources.
pub fn stock(tx: &Tx, lake: &Lake, id: &str) -> Result<Stock> {
    let supply = match Supply::of(lake, id) {
        Err(error) if error.is("TABLE_DAMAGED") => return Ok(Stock::Damaged),
        supply => supply?,
    };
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
        vec![
            aspects::schema(tx, &supply, live)?,
            aspects::freshness(tx, id, &supply, &runs),
            aspects::budget(&supply),
        ]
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
                let outcome: Outcome = row.get(2)?;
                let good = matches!(outcome, Outcome::Completed | Outcome::Reused);
                let some = outcome == Outcome::Partial;
                Ok(Run {
                    run_id: row.get(0)?,
                    store: "usage",
                    started_at: row.get(1)?,
                    status: if good { Status::Succeeded } else { Status::Failed },
                    code: if some { Some(INCOMPLETE.into()) } else { row.get(3)? },
                    retained_bytes: None,
                })
            },
        )?;
    }
    runs.sort_by_key(|run| std::cmp::Reverse(run.started_at));
    runs.truncate(20);
    Ok(runs)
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
