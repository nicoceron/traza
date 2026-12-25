//! Canonical JSON: sorted keys, compact separators, UTF-8. The same logical payload always
//! has the same bytes and therefore the same digest.

use serde::Serialize;
use serde_json::Value;
use sha2::{Digest as _, Sha256};

use crate::Error;

/// The keys are sorted here every time. A map of `serde_json` keeps them in the order they were
/// written as soon as any crate of the program asks for that.
pub fn canonical(value: &impl Serialize) -> String {
    let Ok(mut value) = serde_json::to_value(value) else { return "null".into() };
    value.sort_all_objects();
    value.to_string()
}

/// SHA-256 of the canonical JSON.
pub fn digest(value: &impl Serialize) -> String {
    sha256(canonical(value))
}

/// SHA-256 of raw bytes in lowercase hexadecimal.
pub fn sha256(bytes: impl AsRef<[u8]>) -> String {
    hex::encode(Sha256::digest(bytes.as_ref()))
}

/// Checks a stored canonical record whose digest covers everything except its own field.
///
/// It works on the stored text, so number formatting chosen by another writer survives.
pub fn verify_sealed(stored: &str, field: &str, expected: &str) -> Result<(), Error> {
    let unsealed = without_member(stored, field).ok_or_else(|| {
        Error::integrity("RECORD_SEAL_MISSING", "El registro guardado no tiene sello.")
    })?;
    if sha256(&unsealed) == expected {
        Ok(())
    } else {
        Err(Error::integrity(
            "RECORD_SEAL_INVALID",
            "El registro guardado no coincide con su sello.",
        ))
    }
}

/// Seals a value: computes the digest of its canonical form and stores it in `field`. The text
/// of the value that comes back is canonical too.
pub fn seal(mut value: Value, field: &str) -> (Value, String) {
    if let Some(object) = value.as_object_mut() {
        object.remove(field);
    }
    value.sort_all_objects();
    let hash = sha256(value.to_string());
    if let Some(object) = value.as_object_mut() {
        object.insert(field.into(), Value::String(hash.clone()));
        object.sort_keys();
    }
    (value, hash)
}

/// Removes one top-level member from a JSON object without touching any other byte.
fn without_member(text: &str, field: &str) -> Option<String> {
    let bytes = text.as_bytes();
    let (mut depth, mut index) = (0_usize, 0_usize);
    while index < bytes.len() {
        match bytes[index] {
            b'"' => {
                let end = string_end(bytes, index)?;
                let is_key = depth == 1 && bytes.get(end + 1) == Some(&b':');
                if is_key && &text[index + 1..end] == field {
                    let stop = value_end(bytes, end + 2)?;
                    // Drop the member with exactly one of its neighbouring commas.
                    return Some(if bytes.get(stop) == Some(&b',') {
                        format!("{}{}", &text[..index], &text[stop + 1..])
                    } else if bytes.get(index.wrapping_sub(1)) == Some(&b',') {
                        format!("{}{}", &text[..index - 1], &text[stop..])
                    } else {
                        format!("{}{}", &text[..index], &text[stop..])
                    });
                }
                index = end;
            }
            b'{' | b'[' => depth += 1,
            b'}' | b']' => depth = depth.checked_sub(1)?,
            _ => {}
        }
        index += 1;
    }
    None
}

fn string_end(bytes: &[u8], start: usize) -> Option<usize> {
    let mut index = start + 1;
    while index < bytes.len() {
        match bytes[index] {
            b'\\' => index += 1,
            b'"' => return Some(index),
            _ => {}
        }
        index += 1;
    }
    None
}

fn value_end(bytes: &[u8], start: usize) -> Option<usize> {
    let (mut depth, mut index) = (0_usize, start);
    while index < bytes.len() {
        match bytes[index] {
            b'"' => index = string_end(bytes, index)?,
            b'{' | b'[' => depth += 1,
            b'}' | b']' if depth == 0 => return Some(index),
            b'}' | b']' => depth -= 1,
            b',' if depth == 0 => return Some(index),
            _ => {}
        }
        index += 1;
    }
    None
}
