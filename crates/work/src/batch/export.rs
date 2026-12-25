//! The results of a batch as a file: every row of one exact version, also the ones that failed.

use std::collections::BTreeMap;

use serde::Serialize;
use traza_cases::Cases;
use traza_db::{Event, Tx};
use traza_kit::{At, Error, Result, choice, sha256};
use traza_reports::tabular::strict;

use super::{Batch, BatchState, Item, get, results, saved};
use crate::store::READ;

const LONGEST: usize = 2_000_000;

choice! {
    pub enum Format { Csv = "csv" => "CSV", Json = "json" => "JSON" }
}

pub struct ExportFile {
    pub name: String,
    pub content_type: &'static str,
    pub sha256: String,
    pub body: Vec<u8>,
}

/// Name of a file about one version of a batch.
fn named(batch: &Batch, format: &str) -> String {
    let plain = |c: char| if c.is_ascii_alphanumeric() || c == '-' { c } else { '-' };
    let name: String = batch.batch_id.to_ascii_lowercase().chars().map(plain).take(120).collect();
    format!("lote-{name}-v{}.{format}", batch.version)
}

/// The same results for people, in Excel and with what each case says today.
pub fn workbook(tx: &Tx, cases: &Cases, id: &str) -> Result<ExportFile> {
    let batch = saved(tx, id)?;
    let lines = results::lines(tx, cases, &batch)?;
    let body = results::workbook(&lines)?;
    let event = Event::new("batch_results_exported", READ, "case_collection", id)
        .reason("private_repeated_work")
        .meta("version", batch.version)
        .meta("state", batch.state)
        .meta("format", "xlsx")
        .meta("rows", lines.len());
    tx.audit(event)?;
    Ok(ExportFile {
        name: named(&batch, "xlsx"),
        content_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        sha256: sha256(&body),
        body,
    })
}

const HEADERS: [&str; 19] = [
    "lote_id",
    "lote_version",
    "lote_estado",
    "lote_titulo",
    "politica_version",
    "lote_actualizado",
    "fila",
    "caso_id",
    "caso_revision",
    "identidades_fuente",
    "estado",
    "duplicado_de",
    "intentos",
    "iniciada",
    "generacion_refresco",
    "revision_resultado",
    "codigo_error",
    "error_vista_previa",
    "en_ejecucion_hasta",
];

#[derive(Serialize)]
struct Document<'a> {
    kind: &'static str,
    batch_id: &'a str,
    tenant_id: &'a str,
    title: &'a str,
    policy_version: &'a str,
    version: i64,
    state: BatchState,
    created_at: At,
    updated_at: At,
    exported_at: At,
    item_count: usize,
    state_counts: BTreeMap<&'static str, usize>,
    items: &'a [Item],
}

fn instant(at: At) -> String {
    at.to_string().replace('Z', "+00:00")
}

fn cells(batch: &Batch, item: &Item) -> [String; 19] {
    let number = |value: Option<i64>| value.map(|value| value.to_string()).unwrap_or_default();
    let text = |value: &Option<String>| value.clone().unwrap_or_default();
    let row = &item.row;
    [
        batch.batch_id.clone(),
        batch.version.to_string(),
        batch.state.to_string(),
        batch.title.clone(),
        batch.policy_version.clone(),
        instant(batch.updated_at),
        row.row_id.clone(),
        row.case_id.clone(),
        number(row.case_revision),
        row.source_identities.join(" | "),
        item.state.to_string(),
        text(&row.duplicate_of),
        item.attempts.to_string(),
        if item.ever_started { "si" } else { "no" }.into(),
        item.refresh_generation.to_string(),
        number(item.result_revision),
        text(&item.error_code),
        text(&row.error),
        item.lease_until.map(instant).unwrap_or_default(),
    ]
}

/// Builds the file and leaves a mark of it in the history. Only the current version is kept, so
/// asking for another one is refused instead of answering something else.
pub fn export(tx: &Tx, id: &str, version: i64, format: Format) -> Result<ExportFile> {
    let batch = get(tx, id)?;
    if batch.version != version {
        return Err(Error::conflict(
            "BATCH_EXPORT_VERSION_CHANGED",
            "El lote cambió. Ábrelo de nuevo antes de descargarlo.",
        ));
    }
    let (body, neutralized) = match format {
        Format::Csv => {
            let rows = batch.items.iter().map(|item| cells(&batch, item));
            strict::csv([HEADERS.map(str::to_owned)].into_iter().chain(rows))
        }
        Format::Json => (serde_json::to_string_pretty(&document(&batch, tx.now()))?, 0),
    };
    if body.len() > LONGEST {
        return Err(Error::too_large(
            "BATCH_EXPORT_BOUND",
            "El resultado es demasiado grande para descargarlo.",
        ));
    }
    let sha256 = sha256(&body);
    let event = Event::new("batch_results_exported", READ, "case_collection", id)
        .reason("private_repeated_work")
        .meta("version", batch.version)
        .meta("state", batch.state)
        .meta("format", format)
        .meta("rows", batch.items.len())
        .meta("neutralized_cells", neutralized)
        .meta("export_sha256", &sha256);
    tx.audit(event)?;
    Ok(ExportFile {
        name: named(&batch, format.as_str()),
        content_type: match format {
            Format::Csv => "text/csv; charset=utf-8",
            Format::Json => "application/json",
        },
        sha256,
        body: body.into_bytes(),
    })
}

fn document(batch: &Batch, now: At) -> Document<'_> {
    Document {
        kind: "batch.results/1",
        batch_id: &batch.batch_id,
        tenant_id: &batch.tenant_id,
        title: &batch.title,
        policy_version: &batch.policy_version,
        version: batch.version,
        state: batch.state,
        created_at: batch.created_at,
        updated_at: batch.updated_at,
        exported_at: now,
        item_count: batch.items.len(),
        state_counts: batch.counts(),
        items: &batch.items,
    }
}
