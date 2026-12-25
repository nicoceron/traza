//! What a case keeps of a brief, and the proof that nothing in it changed.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{Error, Result, canon, sha256};

use super::{Chosen, Request, Row, VERSION, unsuitable};
use crate::{manifest::Manifest, selection::Selection};

/// Most bytes of a whole brief.
const WHOLE: usize = 786_432;

/// One place as it was read. The records are kept as the exact text that was sealed, so no other
/// program can change their digests by writing a number in another way.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub selector: Chosen,
    pub manifest_json: String,
    pub selection_json: String,
    pub selection_sha256: String,
    #[serde(default)]
    pub related_manifest_json: Vec<String>,
}

/// The parts of a snapshot, read and proven.
pub struct Opened {
    pub manifest: Manifest,
    pub selection: Selection,
    pub related: Vec<Manifest>,
}

impl Snapshot {
    /// Reads the records again and proves that they belong together.
    pub fn open(&self) -> Result<Opened> {
        let opened = Opened {
            manifest: Manifest::open(&self.manifest_json)?,
            selection: serde_json::from_str(&self.selection_json).map_err(|_| altered())?,
            related: self
                .related_manifest_json
                .iter()
                .map(|text| Manifest::open(text))
                .collect::<Result<_>>()?,
        };
        let (chosen, selection) = (&self.selector, &opened.selection);
        let named = |manifest: &Manifest| (manifest.layer_id.clone(), manifest.revision_id.clone());
        let related: BTreeMap<_, _> = opened.related.iter().map(named).collect();
        let bound = named(&opened.manifest)
            == (chosen.layer_id.clone(), chosen.revision_id.clone())
            && named(&opened.manifest)
                == (selection.layer_id.clone(), selection.revision_id.clone())
            && selection.circle == chosen.circle.map(|spot| spot.circle())
            && selection.related_revisions == chosen.related_revisions
            && related == chosen.related_revisions
            && related.len() == opened.related.len()
            && sha256(&self.selection_json) == self.selection_sha256;
        if bound { Ok(opened) } else { Err(altered()) }
    }
}

/// A brief as a person sees it before saving it, and as a case keeps it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Preview {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshots: Vec<Snapshot>,
    pub comparison: Vec<Row>,
    pub limitations: Vec<String>,
    pub sha256: String,
}

impl Preview {
    /// Reads a saved brief and proves that nothing in it changed.
    pub fn open(payload: &Map<String, Value>) -> Result<Self> {
        let value = Value::Object(payload.clone());
        let (_, sha256) = canon::seal(value.clone(), "sha256");
        let preview: Self = serde_json::from_value(value).map_err(|_| altered())?;
        let chosen = preview.snapshots.iter().map(|snapshot| &snapshot.selector);
        let same = preview.schema_version == VERSION
            && preview.sha256 == sha256
            && chosen.eq(preview.request.selections.iter());
        if same { Ok(preview) } else { Err(altered()) }
    }

    pub(super) fn seal(mut self) -> Result<Self> {
        let value = serde_json::to_value(&self)?;
        let (value, sha256) = canon::seal(value, "sha256");
        if value.to_string().len() > WHOLE {
            return Err(unsuitable());
        }
        self.sha256 = sha256;
        Ok(self)
    }
}

fn altered() -> Error {
    Error::integrity(
        "GEO_BRIEF_INTEGRITY_INVALID",
        "Este análisis guardado no pasó la verificación.",
    )
}
