//! Decides what an uploaded file really is, by its content, and refuses what could do harm:
//! hidden programs, archives that expand without limit and images no screen can hold.

use std::sync::LazyLock;

use regex::Regex;
use traza_kit::{Error, Result, choice};
use unicode_normalization::UnicodeNormalization;

use crate::archive::{Archive, of_word};

/// Largest file a person can send, in bytes.
pub const MAX_BYTES: usize = 10 * 1024 * 1024;
/// Largest image, in pixels. An A3 sheet scanned at 600 points per inch has 70 million.
const MAX_PIXELS: u64 = 150_000_000;
const MAX_NAME: usize = 200;

choice! {
    /// Kinds of file Traza receives. Stored as its media type.
    pub enum Media {
        Pdf = "application/pdf" => "PDF",
        Png = "image/png" => "PNG",
        Jpeg = "image/jpeg" => "JPEG",
        Word = "application/vnd.openxmlformats-officedocument.wordprocessingml.document" => "Word",
        Excel = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" => "Excel",
        Csv = "text/csv" => "CSV",
        Plain = "text/plain" => "Texto",
    }
}

impl Media {
    /// Endings a name of this kind may have. The first one names the downloaded file.
    pub const fn extensions(self) -> &'static [&'static str] {
        match self {
            Self::Pdf => &["pdf"],
            Self::Png => &["png"],
            Self::Jpeg => &["jpg", "jpeg"],
            Self::Word => &["docx"],
            Self::Excel => &["xlsx"],
            Self::Csv => &["csv"],
            Self::Plain => &["txt"],
        }
    }

    /// Whether Traza can read words in it.
    pub const fn readable(self) -> bool {
        !self.image()
    }

    pub const fn image(self) -> bool {
        matches!(self, Self::Png | Self::Jpeg)
    }

    /// The `accept` list of a file field.
    pub fn accept(kinds: &[Self]) -> String {
        let endings = kinds.iter().flat_map(|kind| kind.extensions());
        endings.map(|ending| format!(".{ending}")).collect::<Vec<_>>().join(",")
    }

    /// `PDF, Word o foto en JPEG o PNG`
    pub fn names(kinds: &[Self]) -> String {
        let (photos, files): (Vec<Self>, Vec<Self>) = kinds.iter().partition(|kind| kind.image());
        let mut names: Vec<_> = files.iter().map(|kind| kind.label().to_owned()).collect();
        if !photos.is_empty() {
            let photos: Vec<_> = photos.iter().map(|kind| kind.label()).collect();
            names.push(format!("foto en {}", photos.join(" o ")));
        }
        match names.split_last() {
            Some((last, rest)) if !rest.is_empty() => format!("{} o {last}", rest.join(", ")),
            _ => names.concat(),
        }
    }

    fn claimed(self, declared: &str) -> bool {
        // Systems without an office suite do not know these types and say nothing useful.
        matches!(declared, "" | "application/octet-stream")
            || declared == self.as_str()
            || self == Self::Csv
                && matches!(declared, "application/vnd.ms-excel" | "application/csv" | "text/plain")
    }
}

/// The kind of a file and a name that is safe to show, or why it is not received.
pub fn accept(file_name: &str, declared: &str, bytes: &[u8]) -> Result<(Media, String)> {
    if bytes.is_empty() {
        return Err(Error::invalid("UPLOAD_EMPTY", "El archivo está vacío."));
    }
    if bytes.len() > MAX_BYTES {
        return Err(too_large());
    }
    let ending = file_name.rsplit_once('.').map(|(_, ending)| ending.to_lowercase());
    let media = recognise(bytes, ending.as_deref())?;
    let declared = declared.split(';').next().unwrap_or_default().trim().to_ascii_lowercase();
    let named = ending.is_some_and(|ending| media.extensions().contains(&ending.as_str()));
    if !named || !media.claimed(&declared) {
        return Err(refused(format!(
            "El contenido es {}, pero el nombre dice otra cosa. Guárdalo con la terminación .{} y vuelve a intentarlo.",
            media.label(),
            media.extensions()[0]
        )));
    }
    Ok((media, display_name(file_name, media)))
}

/// Whether the bytes still are what their record says, for files received by an earlier version.
pub(crate) fn is(media: Media, bytes: &[u8]) -> bool {
    recognise(bytes, media.extensions().first().copied()).is_ok_and(|found| found == media)
}

pub(crate) fn too_large() -> Error {
    Error::too_large("UPLOAD_TOO_LARGE", "El archivo pesa más de 10 MB. Envía una versión liviana.")
}

fn refused(message: impl Into<std::borrow::Cow<'static, str>>) -> Error {
    Error::invalid("UPLOAD_TYPE_NOT_ALLOWED", message)
}

fn recognise(bytes: &[u8], ending: Option<&str>) -> Result<Media> {
    if bytes.starts_with(b"%PDF-") {
        return Ok(Media::Pdf);
    }
    if bytes.starts_with(b"\x89PNG\r\n\x1a\n") {
        return image(Media::Png, png_size(bytes));
    }
    if bytes.starts_with(b"\xff\xd8\xff") {
        return image(Media::Jpeg, jpeg_size(bytes));
    }
    if bytes.starts_with(b"PK\x03\x04") {
        return office(bytes);
    }
    if bytes.starts_with(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") {
        return Err(refused(
            "Es un archivo antiguo de Office o tiene contraseña. Guárdalo como .docx o .xlsx, sin contraseña, y vuelve a intentarlo.",
        ));
    }
    match ending {
        Some("csv") if plain_text(bytes).is_some() => Ok(Media::Csv),
        Some("txt") if plain_text(bytes).is_some() => Ok(Media::Plain),
        _ => Err(refused(
            "Este archivo está dañado o no es PDF, Word, Excel, CSV, texto, PNG ni JPEG.",
        )),
    }
}

fn office(bytes: &[u8]) -> Result<Media> {
    let archive = Archive::open(bytes).map_err(refused)?;
    let types = archive.read("[Content_Types].xml", 1_000_000).unwrap_or_default();
    let types = String::from_utf8_lossy(&types).to_lowercase();
    // Office files with programs declare them here, whatever their name says.
    let programs = ["macroenabled", "vbaproject", "macrosheet", "activex"];
    if programs.iter().any(|mark| types.contains(mark)) || archive.names().any(runs_code) {
        return Err(refused(
            "El archivo trae macros u otros programas. Guárdalo sin macros, como .docx o .xlsx, y vuelve a intentarlo.",
        ));
    }
    let word = archive.names().any(|name| of_word(name, "document"));
    if word && types.contains("wordprocessingml.document.main+xml") {
        Ok(Media::Word)
    } else if archive.has("xl/workbook.xml") && types.contains("spreadsheetml.sheet.main+xml") {
        Ok(Media::Excel)
    } else {
        Err(refused(
            "Es un archivo comprimido. Traza recibe documentos de Word (.docx) y de Excel (.xlsx), no carpetas comprimidas.",
        ))
    }
}

fn runs_code(name: &str) -> bool {
    let name = name.to_lowercase();
    let ending = name.rsplit_once('.').map_or("", |(_, ending)| ending);
    name.contains("vbaproject")
        || name.contains("vbadata")
        || name.contains("macrosheets/")
        || name.contains("activex/")
        || matches!(ending, "exe" | "dll" | "scr" | "js" | "vbs" | "bat" | "cmd" | "ps1" | "jar")
}

fn image(media: Media, size: Option<(u32, u32)>) -> Result<Media> {
    match size {
        Some((width, height)) if u64::from(width) * u64::from(height) > MAX_PIXELS => Err(refused(
            "La imagen tiene más puntos de los que se pueden abrir. Redúcela y vuelve a intentarlo.",
        )),
        Some((width, height)) if width > 0 && height > 0 => Ok(media),
        _ => {
            Err(refused("La imagen está dañada. Ábrela, guárdala de nuevo y vuelve a intentarlo."))
        }
    }
}

fn png_size(bytes: &[u8]) -> Option<(u32, u32)> {
    let header = bytes.get(8..33).filter(|header| &header[4..8] == b"IHDR")?;
    let number = |at: usize| Some(u32::from_be_bytes(header.get(at..at + 4)?.try_into().ok()?));
    Some((number(8)?, number(12)?))
}

/// Walks the segments of a JPEG until the one that says its size.
fn jpeg_size(bytes: &[u8]) -> Option<(u32, u32)> {
    let mut at = 2;
    loop {
        let marker = *bytes.get(at + 1)?;
        if *bytes.get(at)? != 0xff {
            return None;
        }
        if marker == 0xff {
            at += 1;
            continue;
        }
        let length = usize::from(u16::from_be_bytes(bytes.get(at + 2..at + 4)?.try_into().ok()?));
        let frame = matches!(marker, 0xc0..=0xcf) && !matches!(marker, 0xc4 | 0xc8 | 0xcc);
        if frame {
            let size = bytes.get(at + 5..at + 9)?;
            let height = u32::from(size[0]) << 8 | u32::from(size[1]);
            let width = u32::from(size[2]) << 8 | u32::from(size[3]);
            return Some((width, height));
        }
        at += 2 + length.max(2);
    }
}

/// The text of a file without format: UTF-8, UTF-16 with its mark, or the encoding of older
/// Windows programs. `None` when it is not text.
pub(crate) fn plain_text(bytes: &[u8]) -> Option<String> {
    let text = match bytes {
        [0xff, 0xfe, rest @ ..] => encoding_rs::UTF_16LE.decode_without_bom_handling(rest).0,
        [0xfe, 0xff, rest @ ..] => encoding_rs::UTF_16BE.decode_without_bom_handling(rest).0,
        _ => {
            let bytes = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes);
            match std::str::from_utf8(bytes) {
                Ok(text) => text.into(),
                Err(_) => encoding_rs::WINDOWS_1252.decode_without_bom_handling(bytes).0,
            }
        }
    };
    let strange = |c: char| c.is_control() && !matches!(c, '\n' | '\r' | '\t' | '\u{c}');
    let odd = text.chars().filter(|c| strange(*c) || *c == '\u{fffd}').count();
    let readable = !text.contains('\0') && odd * 100 <= text.chars().count();
    readable.then(|| text.into_owned())
}

/// The name a person gave the file, without folders or characters that hide its ending.
pub(crate) fn display_name(file_name: &str, media: Media) -> String {
    static HIDDEN: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\p{C}").expect("a valid pattern"));
    let name: String = file_name.nfc().collect::<String>().replace('\\', "/");
    let name = name.rsplit('/').next().unwrap_or_default();
    let name = HIDDEN.replace_all(name, "");
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    let name = name.trim_matches([' ', '.']);
    if name.is_empty() {
        return format!("documento.{}", media.extensions()[0]);
    }
    if name.chars().count() <= MAX_NAME {
        return name.into();
    }
    let (stem, ending) = name.rsplit_once('.').unwrap_or((name, media.extensions()[0]));
    let ending: String = ending.chars().take(10).collect();
    let stem: String = stem.chars().take(190 - ending.len()).collect();
    format!("{stem}.{ending}")
}
