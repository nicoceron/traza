//! One search over what Traza can read, for other programs: the catalogue of the State, the notes
//! about what each source means and the files of the workspace. People use the search box.
//!
//! The three are ordered apart, because the words of a file cannot be weighed against those of a
//! catalogue, and then put together by the place that each result has in its own list.

use std::sync::LazyLock;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value, json};
use traza_atlas::{
    asset::Asset,
    atlas::{At as Is, Atlas, Entry, atlas},
    source::{LAYERS_SEEN, TABLES_SEEN},
};
use traza_cases::folder::{Proof, ProofKind};
use traza_kit::{
    Check, Error, Limit, Result, Rule, Str, choice, digest, rule,
    text::{around, relevance, words},
};
use traza_records::found::{self, Part, Piece};
use traza_source::contract::{self, Contract};
use traza_web::Caller;

/// Letters of the part that has the words.
const SNIPPET: usize = 280;
/// What the first places of each list lose against each other. The usual value for joining lists.
const EVEN: f64 = 60.0;
/// It changes when the same question may get another answer.
static VERSION: LazyLock<String> = LazyLock::new(|| {
    let read = json!(["search/1", TABLES_SEEN, LAYERS_SEEN, contract::version()]);
    format!("search_{}", &digest(&read)[..24])
});

choice! {
    /// How the words are compared. Nothing here is compared by its meaning.
    pub enum Mode { Words = "fts" => "Palabras", Meaning = "vector" => "Significado", Both = "hybrid" => "Ambos" }
}

choice! {
    pub enum Kind {
        Source = "source" => "Fuente",
        Note = "source_note" => "Nota sobre una fuente",
        File = "document" => "Documento",
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Asked {
    query: Str<1, 500>,
    #[serde(default)]
    mode: Option<Mode>,
    #[serde(default)]
    object_types: Vec<String>,
    #[serde(default)]
    source_system_ids: Vec<String>,
    #[serde(default)]
    access_classes: Vec<String>,
    date_from: Option<NaiveDate>,
    date_to: Option<NaiveDate>,
    #[serde(default)]
    top_k: Limit<20, 100>,
}

impl Check for Asked {
    fn check(&self) -> Result<(), Rule> {
        let order = self.date_from.zip(self.date_to).is_none_or(|(from, to)| from <= to);
        rule!(order, "DATE_RANGE_INVALID", "date_to");
        rule!(!words(&self.query).is_empty(), "SEARCH_QUERY_EMPTY", "query");
        Ok(())
    }
}

impl Asked {
    /// Some words among the results of some kinds.
    pub fn of(words: &str, kinds: &[Kind]) -> Result<Self> {
        let query =
            Str::new(words).map_err(|code| Error::validation(Some("query".into()), code))?;
        let asked = Self {
            query,
            mode: Some(Mode::Words),
            object_types: kinds.iter().map(|kind| kind.as_str().to_owned()).collect(),
            source_system_ids: Vec::new(),
            access_classes: Vec::new(),
            date_from: None,
            date_to: None,
            top_k: Limit::default(),
        };
        asked.check()?;
        Ok(asked)
    }

    /// Whether something of these characteristics is among what was asked.
    fn admits(&self, kind: Kind, system: &str, access: &str, date: Option<NaiveDate>) -> bool {
        let any = |asked: &[String], value: &str| {
            asked.is_empty() || asked.iter().any(|asked| asked == value)
        };
        any(&self.object_types, kind.as_str())
            && any(&self.source_system_ids, system)
            && any(&self.access_classes, access)
            && self.date_from.is_none_or(|from| date.is_some_and(|date| date >= from))
            && self.date_to.is_none_or(|to| date.is_some_and(|date| date <= to))
    }
}

#[derive(Debug, Serialize)]
pub struct Hit {
    pub chunk_id: String,
    pub document_id: String,
    pub title: String,
    pub snippet: String,
    pub score: f64,
    /// How much it says about the words, against others of its kind.
    pub fts_score: Option<f64>,
    pub vector_distance: Option<f64>,
    pub metadata: Map<String, Value>,
    pub evidence: Proof,
}

#[derive(Debug, Serialize)]
pub struct Found {
    pub index_version: &'static str,
    pub hits: Vec<Hit>,
    pub warnings: Vec<&'static str>,
    pub trace_id: String,
}

pub fn search(caller: &Caller, asked: &Asked) -> Result<Found> {
    caller.require("search:read")?;
    let mode = asked.mode.unwrap_or(Mode::Both);
    if mode == Mode::Meaning {
        return Err(Error::invalid(
            "VECTOR_INDEX_UNAVAILABLE",
            "Esta búsqueda compara palabras. Pídela sin mode, o con mode=fts.",
        ));
    }
    let most = *asked.top_k;
    let mut hits = Vec::new();
    if caller.can("catalog:read") {
        hits.extend(place(catalogue(asked, most)?));
        hits.extend(place(notes(asked, most)?));
    }
    hits.extend(place(files(caller, asked, most)?));
    hits.sort_by(|one: &Hit, other| {
        other.score.total_cmp(&one.score).then_with(|| one.chunk_id.cmp(&other.chunk_id))
    });
    hits.truncate(most);
    let warnings =
        if mode == Mode::Both { vec!["VECTOR_UNAVAILABLE_FTS_FALLBACK"] } else { vec![] };
    Ok(Found { index_version: &VERSION, hits, warnings, trace_id: caller.actor.trace.clone() })
}

/// Each result with the score of its place in its list.
fn place(hits: Vec<Hit>) -> impl Iterator<Item = Hit> {
    (1..).zip(hits).map(|(place, hit)| Hit { score: 1.0 / (EVEN + f64::from(place)), ..hit })
}

/// A name that is always the same for the same piece of the same version.
fn chunk(parts: &impl Serialize) -> String {
    format!("chunk_{}", digest(parts))
}

fn evidence(
    kind: ProofKind,
    chunk: &str,
    object: &str,
    label: &str,
    access: &str,
) -> Result<Proof> {
    let id = Str::new(format!("evidence_{chunk}")).map_err(Error::internal)?;
    Ok(Proof {
        evidence_id: id,
        evidence_type: kind,
        object_id: object.into(),
        source_revision_id: None,
        label: label.into(),
        access_class: access.into(),
        as_of: None,
        uri: None,
    })
}

fn map(value: Value) -> Map<String, Value> {
    match value {
        Value::Object(map) => map,
        _ => Map::new(),
    }
}

fn catalogue(asked: &Asked, most: usize) -> Result<Vec<Hit>> {
    let atlas = atlas()?;
    let Some((scores, _)) = atlas.score(&asked.query) else { return Ok(Vec::new()) };
    let mut found: Vec<(usize, f32)> = scores.into_iter().collect();
    found.sort_by(|one, other| other.1.total_cmp(&one.1).then(one.0.cmp(&other.0)));
    let terms = words(&asked.query);
    let hit = |(at, score): (usize, f32)| {
        let entry = &atlas.entries[at];
        let asset = Asset::of(atlas, entry);
        asked
            .admits(Kind::Source, asset.system, asset.access, entry.updated)
            .then(|| source(atlas, entry, &asset, score, &terms))
    };
    found.into_iter().filter_map(hit).take(most).collect()
}

fn source(
    atlas: &Atlas,
    entry: &Entry,
    asset: &Asset,
    score: f32,
    terms: &[String],
) -> Result<Hit> {
    let said = said(atlas, entry);
    let chunk = chunk(&json!([asset.id, digest(&said)]));
    let mut evidence =
        evidence(ProofKind::Revision, &chunk, &asset.id, &entry.title, asset.access)?;
    evidence.uri = Some(asset.url.clone()).filter(|url| !url.is_empty());
    let publisher: Vec<&str> =
        Some(entry.publisher.as_str()).into_iter().filter(|p| !p.is_empty()).collect();
    Ok(Hit {
        document_id: asset.id.clone(),
        title: entry.title.clone(),
        snippet: around(&said, terms, SNIPPET),
        score: 0.0,
        fts_score: Some(f64::from(score)),
        vector_distance: None,
        metadata: map(json!({
            "object_type": Kind::Source,
            "source_system_codes": [asset.system],
            "source_asset_id": asset.id,
            "resource_kind": asset.kind,
            "external_id": asset.number,
            "publisher_names": publisher,
            "document_date": entry.updated,
            "page": entry.href(),
        })),
        evidence,
        chunk_id: chunk,
    })
}

/// What a source says of itself: its description and the names of its columns.
fn said(atlas: &Atlas, entry: &Entry) -> String {
    match entry.at {
        Is::Table(at) => {
            let table = &atlas.tables[at];
            let columns: Vec<&str> = table.cols.iter().map(|col| col.name.as_str()).collect();
            format!("{} Columnas: {}.", table.about, columns.join(", "))
        }
        Is::Layer(at) => {
            let layer = &atlas.layers[at];
            format!("{} {}", layer.about, layer.themes.join(", "))
        }
        Is::Portal(at) => atlas.portals[at].about.to_owned(),
    }
}

fn notes(asked: &Asked, most: usize) -> Result<Vec<Hit>> {
    let terms = words(&asked.query);
    let read = |contract: &'static Contract| {
        let said = written(contract);
        let whole = format!("{} {} {said}", contract.title, contract.publisher);
        let has = words(&whole);
        let every = terms.iter().all(|term| has.iter().any(|word| word.starts_with(term)));
        let admitted = asked.admits(Kind::Note, &contract.source_identity, "PUBLIC", None);
        (every && admitted).then(|| (contract, said, relevance(&whole, &terms)))
    };
    let mut found: Vec<_> = contract::all().iter().filter_map(read).collect();
    found.sort_by(|one, other| other.2.total_cmp(&one.2));
    let hit = |(contract, said, score): (&Contract, String, f64)| {
        let id = &contract.mapping_id;
        let chunk = chunk(&json!([id, contract.contract_sha256]));
        let link = contract.reading.evidence.iter().find_map(|receipt| receipt.url.clone());
        let mut evidence = evidence(ProofKind::Manifest, &chunk, id, &contract.title, "PUBLIC")?;
        evidence.uri = link;
        Ok(Hit {
            document_id: id.clone(),
            title: contract.title.clone(),
            snippet: around(&said, &terms, SNIPPET),
            score: 0.0,
            fts_score: Some(score),
            vector_distance: None,
            metadata: map(json!({
                "object_type": Kind::Note,
                "source_system_codes": [contract.source_identity],
                "publisher_names": [contract.publisher],
                "status": contract.status,
            })),
            evidence,
            chunk_id: chunk,
        })
    };
    found.into_iter().take(most).map(hit).collect()
}

/// A note as a text: what each row is, what each field means and what to be careful with.
fn written(contract: &Contract) -> String {
    let note = &contract.reading;
    let fields = note.fields.iter().map(|field| match &field.unit {
        Some(unit) => format!("{}: {}, en {unit}.", field.field, field.meaning),
        None => format!("{}: {}.", field.field, field.meaning),
    });
    let rest = [&note.universe, &note.time_basis, &note.partition, &note.crosswalk, &note.warnings];
    let mut parts: Vec<String> = note.grain.iter().cloned().collect();
    parts.extend(fields);
    parts.extend(rest.into_iter().flatten().cloned());
    parts.join(" ")
}

fn files(caller: &Caller, asked: &Asked, most: usize) -> Result<Vec<Hit>> {
    const ACCESS: &str = "TENANT_PRIVATE";
    let terms = words(&asked.query);
    let found = caller.read(|tx| found::find(tx, &asked.query))?;
    let admitted = found.into_iter().filter(|piece| {
        asked.admits(Kind::File, "tenant-documents", ACCESS, Some(piece.uploaded_at.local_date()))
    });
    let hit = |piece: Piece| {
        let (part, page) = match &piece.part {
            Part::Name => ("name".to_owned(), None),
            Part::Page(number) => (format!("page:{number}"), Some(*number)),
            Part::Value(id) => (format!("value:{id}"), None),
        };
        let chunk = chunk(&json!([piece.document_id, part, digest(&piece.text)]));
        let mut evidence =
            evidence(ProofKind::Document, &chunk, &piece.document_id, &piece.name, ACCESS)?;
        evidence.source_revision_id =
            Str::new(format!("{}:{}", piece.document_id, piece.revision)).ok();
        evidence.as_of = Some(piece.uploaded_at);
        Ok(Hit {
            metadata: map(json!({
                "object_type": Kind::File,
                "case_id": piece.case_id,
                "part": part,
                "page_number": page,
                "document_date": piece.uploaded_at.local_date(),
                "updated_at": piece.uploaded_at,
                "page": piece.href(),
            })),
            snippet: around(&piece.text, &terms, SNIPPET),
            document_id: piece.document_id,
            title: piece.name,
            score: 0.0,
            fts_score: Some(piece.score),
            vector_distance: None,
            evidence,
            chunk_id: chunk,
        })
    };
    admitted.take(most).map(hit).collect()
}
