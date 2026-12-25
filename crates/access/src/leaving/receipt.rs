//! The proof that a workspace was erased. Traza keeps it sealed with a key that is only in its
//! link, so nobody who looks at what is left learns whose it was.

use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use traza_db::{COPY_DAYS, Pepper, Tx, Vault, owned};
use traza_kit::{At, Result, canonical, fmt, sha256, text::together, time};
use traza_web::App;

/// What a workspace has, as people count it: a table, what tells two of its things apart, and
/// how one and several are called.
const KINDS: &[(&str, &str, &str, &str)] = &[
    ("identity_person", "principal_id", "persona", "personas"),
    ("cases_case", "case_id", "caso", "casos"),
    ("document_revision", "document_id", "documento", "documentos"),
    ("reports_report_request", "report_id", "informe", "informes"),
    ("investigation", "investigation_id", "investigación", "investigaciones"),
    ("agent_agent_run", "agent_run_id", "pregunta al asistente", "preguntas al asistente"),
    ("private_list_revision", "list_id", "lista propia", "listas propias"),
    ("follow_thing", "thing_id", "tema seguido", "temas seguidos"),
    ("repeat_watch", "watch_id", "empresa vigilada", "empresas vigiladas"),
    ("identity_api_client", "api_client_id", "clave", "claves"),
];

/// Address where a receipt is read. The token goes where no log keeps it.
pub(crate) fn link(app: &App, token: &str) -> String {
    app.cfg.link(&format!("/comprobante?enlace={token}"))
}

/// What a receipt says, line by line.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub(crate) struct Receipt {
    pub number: String,
    pub lines: Vec<(String, String)>,
    pub copies: At,
}

impl Receipt {
    /// The same as a file that anybody can keep, without its digest.
    fn text(&self) -> String {
        let lines = self.lines.iter().map(|(name, value)| format!("{name}: {value}\n"));
        format!("Comprobante de borrado de Traza {}\n\n{}", self.number, String::from_iter(lines))
    }

    pub fn digest(&self) -> String {
        sha256(self.text())
    }

    pub fn file(&self) -> String {
        format!("{}\nHuella SHA-256 de lo anterior: {}\n", self.text(), self.digest())
    }
}

/// How many things of each kind the workspace of a transaction has.
pub(super) fn count(tx: &Tx) -> Result<Vec<String>> {
    let tables = owned(tx)?;
    let mut found = Vec::new();
    for (table, id, one, many) in KINDS {
        let Some(own) = tables.iter().find(|own| own.table == *table) else { continue };
        let sql = format!("SELECT count(DISTINCT {id}) FROM {table} WHERE {}", own.rows);
        let count = tx.count(&sql, [tx.tenant()?])?;
        if count > 0 {
            found.push(fmt::count(count, one, many));
        }
    }
    Ok(found)
}

/// What is known of a workspace just before it goes.
pub(super) struct Known {
    pub name: String,
    pub asked_by: String,
    pub asked_at: At,
    pub had: Vec<String>,
    pub token: String,
    pub mark: String,
}

/// Writes the receipt in the transaction that erased the workspace.
pub(super) fn keep(tx: &Tx, known: &Known, records: u64) -> Result<Receipt> {
    let copies = tx.now() + TimeDelta::days(COPY_DAYS as i64);
    let number = format!(
        "{}-{}",
        tx.now().local_date().format("%Y%m%d"),
        sha256(Pepper::token())[..6].to_uppercase()
    );
    let line = |name: &str, value: String| (name.to_owned(), value);
    let receipt = Receipt {
        lines: vec![
            line("Espacio", known.name.clone()),
            line("Lo pidió", known.asked_by.clone()),
            line("Lo pidió el", time::moment(known.asked_at)),
            line("Se borró el", time::moment(tx.now())),
            line("Lo que tenía", together(&known.had, "y")),
            line("Registros borrados", fmt::int(records as i64)),
            line("Copias de respaldo", format!("Se borran el {}", super::day(copies))),
        ],
        number,
        copies,
    };
    let sealed = Vault::of(&known.token).seal(&canonical(&receipt))?;
    tx.run(
        "INSERT INTO leaving_receipt (receipt_id, token_hash, mark, erased_at, copies_until,
            records, sha256, sealed) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            &receipt.number,
            sha256(&known.token),
            &known.mark,
            tx.now(),
            copies,
            records as i64,
            receipt.digest(),
            sealed,
        ),
    )?;
    Ok(receipt)
}

/// Opens the receipt of a link.
pub(crate) fn open(tx: &Tx, token: &str) -> Result<Option<Receipt>> {
    let sql = "SELECT sealed FROM leaving_receipt WHERE token_hash = ?";
    let Some(sealed) = tx.value::<String>(sql, [sha256(token)])? else { return Ok(None) };
    Ok(Some(serde_json::from_str(&Vault::of(token).unseal(&sealed)?)?))
}

/// A workspace that still has days left, by the link of its receipt: its name and when it goes.
pub(crate) fn pending(tx: &Tx, token: &str) -> Result<Option<(String, At)>> {
    let sql = "SELECT tenant_id, due_at FROM leaving WHERE token_hash = ?";
    let found = tx.one(sql, [sha256(token)], |row| Ok((row.get::<_, String>(0)?, row.get(1)?)))?;
    let Some((tenant, due)) = found else { return Ok(None) };
    Ok(Some((crate::workspace::name(tx, &tenant)?, due)))
}

/// What whoever keeps the service sees of a receipt.
pub(crate) struct Kept {
    pub number: String,
    pub erased_at: At,
    pub copies: At,
    pub records: i64,
    pub digest: String,
}

/// The receipts of the last workspaces that went, the newest first.
pub(crate) fn kept(tx: &Tx) -> Result<Vec<Kept>> {
    tx.require("organization:create")?;
    tx.all(
        "SELECT receipt_id, erased_at, copies_until, records, sha256 FROM leaving_receipt
         ORDER BY erased_at DESC LIMIT 200",
        [],
        |row| {
            Ok(Kept {
                number: row.get(0)?,
                erased_at: row.get(1)?,
                copies: row.get(2)?,
                records: row.get(3)?,
                digest: row.get(4)?,
            })
        },
    )
}
