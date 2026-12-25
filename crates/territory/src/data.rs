//! Published reference data that travels inside the program. `data/README.md` says where each
//! file comes from. Each one is opened once, when something first needs it.

use std::io::Read as _;

pub const DANE: &[u8] = include_bytes!("../data/dane-2026-09-04.json.gz");
pub const MEANINGS: &[u8] = include_bytes!("../data/dane-meanings.json.zst");
pub const ESTIMATES: &[u8] = include_bytes!("../data/estimates.jsonl.zst");
pub const STUDIES: &str = include_str!("../data/studies.json");
pub const DIVIPOLA: &[u8] = include_bytes!("../data/divipola.tsv.zst");
pub const DEPARTMENTS: &[u8] = include_bytes!("../data/departments.json.zst");
pub const INDUSTRY: &[u8] = include_bytes!("../data/industry.json.zst");
pub const ANSWERS: &str = include_str!("../data/answers.json");

/// These bytes are part of the program: failing to open them is a broken build, never something
/// a person or a source did.
const BROKEN: &str = "an embedded file opens";

pub fn text(packed: &[u8]) -> String {
    String::from_utf8(zstd::decode_all(packed).expect(BROKEN)).expect(BROKEN)
}

pub fn gzip_text(packed: &[u8]) -> String {
    let mut text = String::new();
    flate2::read::GzDecoder::new(packed).read_to_string(&mut text).expect(BROKEN);
    text
}

pub fn json<T: serde::de::DeserializeOwned>(text: &str) -> T {
    serde_json::from_str(text).expect(BROKEN)
}

/// Reads JSON that borrows from a text kept for the life of the program.
pub fn borrowed<T: serde::Deserialize<'static>>(text: &'static str) -> T {
    serde_json::from_str(text).expect(BROKEN)
}
