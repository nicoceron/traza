//! Finds files by their name and by what they say.

use traza_cases::folder::VISIBLE;
use traza_db::Tx;
use traza_kit::{
    At, Result,
    text::{relevance, words},
};

/// Pieces that are compared to choose the best ones. The newest go first.
const COMPARED: usize = 500;
/// How much more the name of a file says about it than one of its pages.
const NAME: f64 = 3.0;

/// The part of a file that has the words.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Part {
    Name,
    Page(u32),
    /// Something that a person took note of.
    Value(String),
}

/// A piece of a file that has every word that was asked.
pub struct Piece {
    pub case_id: String,
    pub case_title: String,
    pub document_id: String,
    pub revision: i64,
    pub name: String,
    pub uploaded_at: At,
    pub part: Part,
    pub text: String,
    pub score: f64,
}

impl Piece {
    /// The page where a person reads it.
    pub fn href(&self) -> String {
        let page = match self.part {
            Part::Page(number) => format!("?pagina={number}"),
            Part::Name | Part::Value(_) => String::new(),
        };
        format!("/cases/{}/documentos/{}{page}", self.case_id, self.document_id)
    }
}

/// Every word, wherever it is. The last one may be half written.
fn asked(tenant: &str, words: &[String]) -> String {
    let words: Vec<String> = words.iter().map(|word| format!("\"{word}\"")).collect();
    let tenant = tenant.replace('"', "\"\"");
    format!("tenant : \"{tenant}\" AND text : ({}*)", words.join(" AND "))
}

/// The best pieces first, of the files that the person may open. What the other company has not
/// handed in yet stays out, because it can still take it back, and so does the text of a file
/// that did not pass its checks.
pub fn find(tx: &Tx, query: &str) -> Result<Vec<Piece>> {
    let words = words(query);
    if words.is_empty() || !tx.can("case:read") {
        return Ok(Vec::new());
    }
    let tenant = tx.tenant()?;
    let mut found = tx.all(
        &format!(
            "SELECT c.case_id, c.title, s.document_id, s.revision, n.text, d.uploaded_at,
                    w.kind, w.item_key, t.text
             FROM document_words f
             JOIN document_word w ON w.word_id = f.rowid AND w.tenant_id = ?1
             JOIN document_content t ON t.tenant_id = w.tenant_id AND t.document_id = w.document_id
                AND t.kind = w.kind AND t.item_key = w.item_key
             JOIN document_content n ON n.tenant_id = w.tenant_id AND n.document_id = w.document_id
                AND n.kind = 'name'
             JOIN document_state s ON s.tenant_id = w.tenant_id AND s.document_id = w.document_id
             JOIN (SELECT tenant_id, document_id, payload_json ->> '$.uploaded_at' AS uploaded_at
                   FROM document_revision WHERE revision = 1) d
                ON d.tenant_id = w.tenant_id AND d.document_id = w.document_id
             JOIN cases_case c ON c.case_id = s.case_id AND c.tenant_id = s.tenant_id
             WHERE document_words MATCH ?2 AND {VISIBLE}
               AND (s.quarantine = 'clean'
                    OR (w.kind = 'name' AND s.quarantine NOT IN ('deletion_pending', 'deleted')))
               AND (s.request_id IS NULL OR EXISTS (
                    SELECT 1 FROM kyb_submission k, json_each(k.payload_json, '$.documents') h
                    WHERE k.tenant_id = s.tenant_id AND k.request_id = s.request_id
                      AND h.value ->> '$.document_id' = s.document_id))
             ORDER BY d.uploaded_at DESC, w.word_id LIMIT ?3"
        ),
        (tenant, asked(tenant, &words), COMPARED as i64),
        |row| {
            let (kind, key): (String, String) = (row.get(6)?, row.get(7)?);
            let part = match kind.as_str() {
                "name" => Part::Name,
                "page" => Part::Page(key.parse().unwrap_or(1)),
                _ => Part::Value(key),
            };
            Ok(Piece {
                case_id: row.get(0)?,
                case_title: row.get(1)?,
                document_id: row.get(2)?,
                revision: row.get(3)?,
                name: row.get(4)?,
                uploaded_at: row.get(5)?,
                part,
                text: row.get(8)?,
                score: 0.0,
            })
        },
    )?;
    for piece in &mut found {
        let weight = if piece.part == Part::Name { NAME } else { 1.0 };
        piece.score = weight * relevance(&piece.text, &words);
    }
    found.sort_by(|one, other| other.score.total_cmp(&one.score));
    Ok(found)
}
