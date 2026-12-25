//! What the pages of a copy show, for a program: one file for each kind of thing, with every
//! version of it. Keys, sessions, unfinished drafts and what Traza needs to run stay out.

use serde_json::{Map, Value};
use traza_cases::folder::VISIBLE;
use traza_db::{
    Actor, Tx, owned,
    rusqlite::{Row, types::ValueRef},
};
use traza_kit::{At, Error, Result, canonical};
use traza_web::Shared;

use crate::pack::Pack;

/// The folder of these files.
pub const DATA: &str = "datos";
/// How much is read before it goes to the ZIP.
const PIECE: usize = 1 << 16;

/// Tables that go in a copy and the name of their file. The others never do.
const TABLES: &[(&str, &str)] = &[
    ("agent_agent_run", "asistente-respuestas"),
    ("agent_tool_call", "asistente-pasos"),
    ("assistant_question", "asistente-preguntas"),
    ("assistant_record", "asistente-registros"),
    ("audit_audit_event", "historial"),
    ("cases_case_note", "notas"),
    ("document_content", "documentos-texto"),
    ("document_extraction_revision", "documentos-valores"),
    ("document_proof_revision", "documentos-soportes"),
    ("document_revision", "documentos"),
    ("follow_news", "siguiendo-novedades"),
    ("follow_thing", "siguiendo"),
    ("identity_mapping_revision", "registros-parecidos"),
    ("identity_membership", "personas"),
    ("investigation", "investigaciones"),
    ("investigation_attachment", "investigaciones-en-casos"),
    ("investigation_event", "investigaciones-historial"),
    ("investigation_observation", "investigaciones-registros"),
    ("investigation_plan_revision", "investigaciones-planes"),
    ("investigation_run", "investigaciones-corridas"),
    ("investigation_step", "investigaciones-pasos"),
    ("kyb_request_revision", "solicitudes"),
    ("kyb_submission", "solicitudes-respuestas"),
    ("kyb_template_revision", "solicitudes-plantillas"),
    ("lifecycle_case", "conservacion"),
    ("lifecycle_hold", "conservacion-ordenes"),
    ("ownership_declaration_revision", "duenos"),
    ("private_list_entry_revision", "listas-entradas"),
    ("private_list_revision", "listas"),
    ("private_list_version", "listas-versiones"),
    ("product_feedback_revision", "opiniones"),
    ("repeat_batch", "lotes"),
    ("repeat_change_revision", "cambios"),
    ("repeat_portfolio", "portafolios"),
    ("repeat_watch", "seguimientos"),
    ("report_derivative", "informes-derivados"),
    ("reports_report_request", "informes"),
    ("review_policy_revision", "politicas"),
    ("saved_query", "consultas"),
    ("suggestion_revision", "sugerencias"),
    ("support_request_revision", "ayuda"),
    ("work_batch_source", "lotes-archivos"),
    ("work_revision", "casos"),
];

/// What a table has that nobody can open in Traza, so it does not leave with the copy either.
fn shown(table: &str, columns: &[String]) -> String {
    if table == "private_list_entry_revision" {
        // The entries of a list whose time is over wait to be erased.
        return format!(
            " AND list_id IN (SELECT r.list_id FROM private_list_revision r
                WHERE r.tenant_id = ?1 AND r.retain_until >= '{}' AND r.revision =
                    (SELECT max(n.revision) FROM private_list_revision n
                     WHERE n.tenant_id = r.tenant_id AND n.list_id = r.list_id))",
            At::now().date_naive()
        );
    }
    if columns.iter().any(|column| column == "case_id") {
        return format!(
            " AND (case_id IS NULL OR case_id IN
                (SELECT c.case_id FROM cases_case c WHERE c.tenant_id = ?1 AND {VISIBLE}))"
        );
    }
    String::new()
}

/// Columns that open a door or only matter while something runs.
fn private(column: &str) -> bool {
    ["token", "lease", "secret", "issuer", "subject", "key_hash", "request_hash", "operation_key"]
        .iter()
        .any(|part| column.contains(part))
        && !matches!(column, "subject_case_id" | "subject_identity")
}

/// Writes them all. It reads the database without waiting, so it runs on a thread of its own.
pub fn write(app: &Shared, actor: &Actor, pack: &Pack) -> Result<()> {
    app.db.read(actor, |tx| {
        let tables = owned(tx)?;
        for (table, name) in TABLES {
            let own = tables.iter().find(|own| own.table == *table);
            let own = own.ok_or_else(|| Error::internal(format!("there is no table {table}")))?;
            one(tx, table, &own.rows, name, pack)?;
        }
        Ok(())
    })
}

fn one(tx: &Tx, table: &str, rows: &str, name: &str, pack: &Pack) -> Result<()> {
    let columns: Vec<String> = tx.values("SELECT name FROM pragma_table_info(?)", [table])?;
    // In the order in which each row was written, where the table remembers it.
    let bare = "SELECT 1 FROM pragma_table_list WHERE name = ? AND wr = 1";
    let order = if tx.exists(bare, [table])? { "" } else { " ORDER BY rowid" };
    let shown = shown(table, &columns);
    let kept: Vec<(usize, &str)> = columns
        .iter()
        .enumerate()
        .filter(|(_, column)| !private(column))
        .map(|(at, column)| (at, column.as_str()))
        .collect();
    let mut text = String::from("[");
    let mut first = true;
    let sql = format!("SELECT * FROM {table} WHERE ({rows}){shown}{order}");
    tx.each(&sql, [tx.tenant()?], |row| {
        if first {
            pack.begin(&format!("{DATA}/{name}.json"))?;
        }
        text.push_str(if first { "\n" } else { ",\n" });
        first = false;
        text.push_str(&canonical(&object(row, &kept)?));
        if text.len() >= PIECE {
            pack.add(std::mem::take(&mut text))?;
        }
        Ok(true)
    })?;
    if first {
        return Ok(());
    }
    text.push_str("\n]\n");
    pack.add(text)
}

fn object(row: &Row<'_>, columns: &[(usize, &str)]) -> Result<Value> {
    let mut object = Map::new();
    for (at, column) in columns {
        let value = match row.get_ref(*at)? {
            ValueRef::Null => Value::Null,
            ValueRef::Integer(number) => number.into(),
            ValueRef::Real(number) => number.into(),
            ValueRef::Blob(_) => continue,
            ValueRef::Text(text) => {
                let text = String::from_utf8_lossy(text);
                match column.strip_suffix("_json") {
                    Some(_) => serde_json::from_str(&text)?,
                    None => Value::String(text.into_owned()),
                }
            }
        };
        object.insert(column.trim_end_matches("_json").into(), value);
    }
    Ok(Value::Object(object))
}
