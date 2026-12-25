//! The compressed folder inside Word and Excel files.
//!
//! A small reader of its own, used both to decide whether a file is received and to read it, so
//! the two can never see different contents. It trusts nothing the file declares: every size is
//! checked against the bytes that exist and every piece is read up to a limit.

use std::io::Read;

use flate2::read::DeflateDecoder;

const MAX_PARTS: usize = 4_000;
/// What all the parts may add up to once expanded.
const MAX_EXPANDED: u64 = 200 * 1024 * 1024;

const DAMAGED: &str =
    "El archivo está dañado o incompleto. Ábrelo, guárdalo de nuevo y vuelve a intentarlo.";
const LOCKED: &str = "El archivo tiene contraseña. Quítasela y vuelve a intentarlo.";
const HUGE: &str =
    "El archivo se expande más de lo que Traza puede leer. Divídelo y vuelve a intentarlo.";
const UNSAFE: &str = "El archivo trae rutas que apuntan fuera de él y no se puede recibir.";

struct Part {
    name: String,
    packed: bool,
    start: usize,
    end: usize,
}

pub(crate) struct Archive<'a> {
    bytes: &'a [u8],
    parts: Vec<Part>,
}

impl<'a> Archive<'a> {
    /// Lists the parts of the archive, or says why it cannot be received.
    pub fn open(bytes: &'a [u8]) -> Result<Self, &'static str> {
        let (count, mut at) = directory(bytes).ok_or(DAMAGED)?;
        if count > MAX_PARTS {
            return Err(HUGE);
        }
        let (mut parts, mut expanded, mut stored) = (Vec::with_capacity(count), 0_u64, 0_usize);
        for _ in 0..count {
            let entry = bytes.get(at..at + 46).filter(|entry| entry.starts_with(b"PK\x01\x02"));
            let entry = entry.ok_or(DAMAGED)?;
            let [flags, method] = [short(entry, 8), short(entry, 10)];
            let [packed, size, offset] = [long(entry, 20), long(entry, 24), long(entry, 42)];
            let [name, extra, comment] = [short(entry, 28), short(entry, 30), short(entry, 32)];
            let name = bytes.get(at + 46..at + 46 + name).ok_or(DAMAGED)?;
            at += 46 + name.len() + extra + comment;
            if flags & 0x41 != 0 {
                return Err(LOCKED);
            }
            if !matches!(method, 0 | 8) || [packed, size, offset].contains(&(u32::MAX as usize)) {
                return Err(DAMAGED);
            }
            expanded += size as u64;
            stored += packed;
            // Parts that share bytes are how a small archive becomes an endless one.
            if expanded > MAX_EXPANDED || stored > bytes.len() {
                return Err(HUGE);
            }
            let name = String::from_utf8_lossy(name).into_owned();
            if !inside(&name) {
                return Err(UNSAFE);
            }
            let start = content(bytes, offset).ok_or(DAMAGED)?;
            let end = start.checked_add(packed).filter(|end| *end <= bytes.len());
            parts.push(Part { name, packed: method == 8, start, end: end.ok_or(DAMAGED)? });
        }
        Ok(Self { bytes, parts })
    }

    pub fn names(&self) -> impl Iterator<Item = &str> {
        self.parts.iter().map(|part| part.name.as_str())
    }

    pub fn has(&self, name: &str) -> bool {
        self.names().any(|known| known == name)
    }

    /// The content of a part, or `None` when it is missing, damaged or larger than `limit`.
    pub fn read(&self, name: &str, limit: u64) -> Option<Vec<u8>> {
        let part = self.parts.iter().find(|part| part.name == name)?;
        let source = &self.bytes[part.start..part.end];
        let mut content = Vec::new();
        let read = if part.packed {
            DeflateDecoder::new(source).take(limit + 1).read_to_end(&mut content)
        } else {
            source.take(limit + 1).read_to_end(&mut content)
        };
        read.ok().filter(|size| *size as u64 <= limit)?;
        Some(content)
    }
}

/// Whether a part of a Word file is one of its headers, notes and so on. Some programs number
/// them all: `word/header2.xml` is a `header` and `word/document1.xml` is the `document`.
pub(crate) fn of_word(name: &str, part: &str) -> bool {
    name.strip_prefix("word/")
        .and_then(|name| name.strip_prefix(part))
        .and_then(|rest| rest.strip_suffix(".xml"))
        .is_some_and(|number| number.bytes().all(|b| b.is_ascii_digit()))
}

/// How many parts the archive has and where its list starts.
fn directory(bytes: &[u8]) -> Option<(usize, usize)> {
    let from = bytes.len().checked_sub(22)?;
    let end = (from.saturating_sub(65_535)..=from).rev().find(|at| {
        bytes[*at..].starts_with(b"PK\x05\x06") && at + 22 + short(&bytes[*at..], 20) == bytes.len()
    })?;
    let record = &bytes[end..];
    let (disk, count, size, start) =
        (short(record, 4), short(record, 10), long(record, 12), long(record, 16));
    let whole = disk == 0 && count > 0 && short(record, 8) == count;
    (whole && start.checked_add(size) == Some(end)).then_some((count, start))
}

/// Where the content of a part starts, after its own header.
fn content(bytes: &[u8], offset: usize) -> Option<usize> {
    let header = bytes.get(offset..offset + 30).filter(|h| h.starts_with(b"PK\x03\x04"))?;
    Some(offset + 30 + short(header, 26) + short(header, 28))
}

fn inside(name: &str) -> bool {
    !name.is_empty()
        && !name.starts_with('/')
        && !name.contains(['\\', '\0', ':'])
        && name.split('/').all(|part| part != "..")
}

fn short(bytes: &[u8], at: usize) -> usize {
    usize::from(u16::from_le_bytes([bytes[at], bytes[at + 1]]))
}

fn long(bytes: &[u8], at: usize) -> usize {
    u32::from_le_bytes([bytes[at], bytes[at + 1], bytes[at + 2], bytes[at + 3]]) as usize
}
