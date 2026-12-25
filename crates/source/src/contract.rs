//! What the fields of each source mean, written down so that a person can review it.

use serde::{Deserialize, Serialize};

/// One reviewed description of a source and the sources of Traza that rely on it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Contract {
    pub mapping_id: String,
    pub contract_sha256: String,
    pub used_by: Vec<String>,
}
