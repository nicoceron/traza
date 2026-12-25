//! Entries that come in from a file and go out to another one.

use serde_json::json;
use traza_cases::request_hash;
use traza_db::{Event, Key, Tx};
use traza_kit::{Error, List, Result, digest, sha256};

use super::{
    commands::{current, replay},
    intake::{self, ImportCommit, ImportOptions, ImportPreview, Plan, Planned, RowAction},
    model::{
        Changed, DigitOrigin, Entry, EntryContent, EntryNit, ExportFile, ImportReceipt, Reason,
        Source, Version,
    },
    reading::FORMULA,
    store::{self, card, damaged, int, scope, version},
    writing::{EntryChange, MANAGE, commit, finish},
};
use crate::tabular::workbook;

/// What importing would do. Nothing is written and the file is not kept.
pub fn plan(tx: &Tx, id: &str, options: &ImportOptions) -> Result<Plan> {
    scope(tx, MANAGE)?;
    let card = current(tx, id, options.expected_version)?;
    intake::plan(&card, options, &store::known(tx, &card)?, tx.now().date())
}

pub fn preview(tx: &Tx, id: &str, options: &ImportOptions) -> Result<ImportPreview> {
    Ok(plan(tx, id, options)?.preview)
}

pub fn import(tx: &Tx, id: &str, body: &ImportCommit, key: &Key) -> Result<Changed> {
    scope(tx, MANAGE)?;
    let action = format!("import:{id}");
    if let Some(answer) = replay(tx, key, &action, body)? {
        return Ok(answer);
    }
    let card = current(tx, id, body.expected_version)?;
    let plan = plan(tx, id, &body.options())?;
    if plan.preview.preview_sha256 != body.preview_sha256 {
        return Err(Error::conflict(
            "PRIVATE_LIST_PREVIEW_CHANGED",
            "La lista o el archivo cambiaron después de la vista previa. Revísala otra vez.",
        ));
    }
    let skips = |code: &&&str| **code == "ERROR_ROWS_PRESENT" && body.skip_invalid_rows;
    let blockers: Vec<_> = plan.preview.blockers.iter().filter(|code| !skips(code)).collect();
    if let Some(first) = blockers.first() {
        let reason = traza_kit::error::explain(first).unwrap_or("Todavía no se puede importar.");
        return Err(
            Error::invalid("PRIVATE_LIST_IMPORT_BLOCKED", reason).with("blockers", json!(blockers))
        );
    }
    let skipped = plan.skipped();
    let receipt = ImportReceipt {
        file_sha256: plan.preview.file_sha256.clone(),
        file_bytes: int(plan.preview.file_bytes),
        rows_total: int(plan.preview.rows_total),
        delimiter: body.delimiter,
        has_header: body.has_header,
        mapping: body.mapping.clone(),
        mode: body.mode,
        skipped_total: int(skipped.len()),
        skipped: List::new(skipped.into_iter().take(200).collect()).map_err(Error::internal)?,
        preview_sha256: plan.preview.preview_sha256.clone(),
    };
    let gone = Reason::new("Retirada por importación de reemplazo.").map_err(Error::internal)?;
    let writes = |row: &Planned| matches!(row.action, RowAction::New | RowAction::Update);
    let mut changes: Vec<EntryChange> = plan
        .rows
        .into_iter()
        .filter(writes)
        .filter_map(|row| Some(EntryChange { previous: row.target, content: Ok(row.content?) }))
        .collect();
    let leave = |entry| EntryChange { previous: Some(entry), content: Err(gone.clone()) };
    changes.extend(plan.removals.into_iter().map(leave));
    let changed = commit(tx, &card, &changes, (Source::Import, Some(&receipt)), &body.reason)?;
    let version = changed.version.as_ref().ok_or_else(damaged)?;
    let details = json!({
        "version": version.version,
        "file_sha256": receipt.file_sha256,
        "added": version.added,
        "updated": version.updated,
        "removed": version.removed,
        "skipped": receipt.skipped_total,
    });
    let command = (key, "import", request_hash(&action, body));
    finish(tx, command, "content_versioned", details, changed)
}

/// The entries of one version, checked against its seal, ready to leave the workspace.
fn outgoing(tx: &Tx, id: &str, wanted: Option<i64>) -> Result<(Version, Vec<Entry>)> {
    scope(tx, MANAGE)?;
    let card = card(tx, id, None)?;
    let number = store::readable(tx, &card, wanted)?;
    if number == 0 {
        return Err(Error::missing(
            "PRIVATE_LIST_EMPTY_VERSION",
            "La lista todavía no tiene entradas para descargar.",
        ));
    }
    let version = version(tx, id, number)?;
    let (entries, manifest) = store::entries(tx, id, number)?;
    if version.manifest_sha256 == *manifest {
        return Ok((version, entries));
    }
    Err(Error::integrity(
        "PRIVATE_LIST_MANIFEST_MISMATCH",
        "Las entradas de esta versión no coinciden con su sello. Avísanos para revisarlo.",
    ))
}

/// Downloading a list leaves a mark in the history: which version and what file, not what it says.
fn left(tx: &Tx, version: &Version, rows: usize, neutralized: i64, sha256: String) -> Result<()> {
    tx.audit(
        Event::new("private_list.exported", MANAGE, "private_list", &version.list_id)
            .reason("tenant_private_list_export")
            .meta("version", version.version)
            .meta("manifest_sha256", &version.manifest_sha256)
            .meta("rows", rows)
            .meta("neutralized_cells", neutralized)
            .meta("export_sha256", sha256),
    )?;
    Ok(())
}

fn file_name(version: &Version, extension: &str) -> String {
    let plain = |c: char| if c.is_ascii_alphanumeric() || c == '-' { c } else { '-' };
    let name: String = version.list_id.to_ascii_lowercase().chars().map(plain).collect();
    format!("lista-privada-{name}-v{}.{extension}", version.version)
}

/// The entries of one version as delimited text that can be imported again.
pub fn export(tx: &Tx, id: &str, wanted: Option<i64>) -> Result<ExportFile> {
    let (version, entries) = outgoing(tx, id, wanted)?;
    let (csv, neutralized) = to_csv(&entries);
    left(tx, &version, entries.len(), neutralized, digest(&["private-list-export/1", &csv]))?;
    Ok(ExportFile {
        filename: file_name(&version, "csv"),
        list_id: version.list_id,
        version: version.version,
        manifest_sha256: version.manifest_sha256,
        content_type: "text/csv; charset=utf-8",
        rows: int(entries.len()),
        neutralized_cells: neutralized,
        csv,
    })
}

/// The same entries as an Excel file, with its name. Every cell is text there.
pub fn export_workbook(tx: &Tx, id: &str, wanted: Option<i64>) -> Result<(String, Vec<u8>)> {
    const NAMES: [&str; 8] = [
        "NIT",
        "Dígito calculado",
        "Nombre",
        "Otros nombres",
        "Categoría",
        "Nota",
        "Referencia",
        "Vigente hasta",
    ];
    let (version, entries) = outgoing(tx, id, wanted)?;
    let contents = entries.iter().filter_map(|entry| entry.content.as_ref());
    let rows: Vec<_> = [NAMES.map(str::to_owned)]
        .into_iter()
        .chain(contents.map(cells))
        .map(|row| row.to_vec())
        .collect();
    let file = workbook("Lista propia", &[16, 10, 38, 34, 26, 38, 20, 16], &rows)?;
    left(tx, &version, entries.len(), 0, sha256(&file))?;
    Ok((file_name(&version, "xlsx"), file))
}

fn cells(content: &EntryContent) -> [String; 8] {
    let nit = content.identifier.as_ref();
    let declared = |nit: &EntryNit| {
        // The NIT keeps the form it had, so importing the file again changes nothing.
        if nit.check_digit_status == DigitOrigin::Declared { nit.full() } else { nit.value.clone() }
    };
    let aliases: Vec<_> = content.aliases.iter().map(ToString::to_string).collect();
    [
        nit.map(declared).unwrap_or_default(),
        nit.map(|nit| nit.check_digit.clone()).unwrap_or_default(),
        content.primary_name.to_string(),
        aliases.join(" | "),
        content.category.to_string(),
        content.private_note.to_string(),
        content.source_reference.to_string(),
        content.valid_until.map(|date| date.to_string()).unwrap_or_default(),
    ]
}

const EXPORT_HEADERS: [&str; 8] =
    ["nit", "dv_calculado", "nombre", "alias", "categoria", "nota", "referencia", "vigente_hasta"];

/// Every cell goes between quotes, and one that a spreadsheet would run as a formula gets a
/// leading apostrophe that turns it into text.
fn to_csv(entries: &[Entry]) -> (String, i64) {
    let mut out = String::new();
    let mut neutralized = 0;
    let contents = entries.iter().filter_map(|entry| entry.content.as_ref());
    for row in [EXPORT_HEADERS.map(str::to_owned)].into_iter().chain(contents.map(cells)) {
        for (at, cell) in row.iter().enumerate() {
            let guard = if cell.starts_with(FORMULA) { "'" } else { "" };
            neutralized += i64::from(!guard.is_empty());
            let comma = if at > 0 { "," } else { "" };
            out.push_str(&format!("{comma}\"{guard}{}\"", cell.replace('"', "\"\"")));
        }
        out.push_str("\r\n");
    }
    (out, neutralized)
}
