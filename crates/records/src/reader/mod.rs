//! Reads the words of a file in a process of its own.
//!
//! Files come from strangers, so nothing they contain is opened inside the server. Traza starts
//! a copy of itself that receives one file, answers with plain text and ends. The copy has no
//! secrets, little memory and little time. If a file breaks it, the server only learns that the
//! file could not be read.

mod pdf;
mod sheet;
mod word;

use std::{
    io::{Read, Write},
    process::Stdio,
    sync::LazyLock,
    time::Duration,
};

use regex::Regex;
use serde::{Deserialize, Serialize};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    process::Command,
    sync::Semaphore,
    time::timeout,
};
use unicode_normalization::UnicodeNormalization;

use crate::inspect::{self, Media};

/// Most pages Traza reads from a file.
pub const MAX_PAGES: usize = 200;
/// Longest text kept for a page, in characters.
pub const MAX_PAGE_CHARS: usize = 20_000;

/// Tells the copy what it was started for.
const ORDER: &str = "leer-archivo";
/// First line of a good answer. A program that never calls [`answer_and_exit`] lacks it.
const GREETING: &[u8] = b"traza-lector/1\n";
const MAX_ANSWER: u64 = 24 * 1024 * 1024;
const MAX_WAIT: Duration = Duration::from_secs(60);
const MAX_CPU_SECONDS: u64 = 30;
const MAX_MEMORY: u64 = 512 * 1024 * 1024;
/// How a copy ends when a file asks for more than it may use. Trying again would not help.
const TOO_SLOW: i32 = 3;
const TOO_BIG: i32 = 4;
/// Room for documents nested deeply without ending the process.
const STACK: usize = 64 * 1024 * 1024;

/// Marks the end of a page until [`divide`] cuts there.
const BREAK: char = '\u{c}';
/// Empty cells kept between two that say something. More of them are not a table anyone reads.
const MAX_GAP: usize = 50;

/// The words of one page.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Piece {
    pub text: String,
    pub truncated: bool,
}

/// Why a file has no text to show.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Failure {
    pub code: &'static str,
    /// The file may be fine and only the attempt failed.
    pub retry: bool,
}

const fn broken(code: &'static str) -> Failure {
    Failure { code, retry: false }
}

const fn unlucky(code: &'static str) -> Failure {
    Failure { code, retry: true }
}

/// Reasons the copy may give. Anything else it says is not trusted.
const REASONS: [&str; 5] =
    ["PDF_ENCRYPTED", "PDF_WITHOUT_PAGES", "PDF_PAGE_LIMIT", "PDF_UNREADABLE", "FILE_UNREADABLE"];

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
enum Answer {
    Pages(Vec<Piece>),
    Failed(String),
}

/// Starts the copies, a few at a time.
pub struct Reader {
    turns: Semaphore,
}

impl Default for Reader {
    fn default() -> Self {
        Self { turns: Semaphore::new(2) }
    }
}

impl Reader {
    /// The text of every page, in order. A page without words is empty.
    pub async fn read(&self, media: Media, bytes: &[u8]) -> Result<Vec<Piece>, Failure> {
        let _turn = self.turns.acquire().await.map_err(|_| unlucky("EXTRACTION_PROCESS_FAILED"))?;
        let answer = timeout(MAX_WAIT, ask(media, bytes));
        let answer = answer.await.map_err(|_| broken("EXTRACTION_TIMEOUT"))??;
        let answer = answer.strip_prefix(GREETING).ok_or(unlucky("EXTRACTION_PROCESS_FAILED"))?;
        let invalid = broken("EXTRACTION_OUTPUT_INVALID");
        match serde_json::from_slice(answer).map_err(|_| invalid)? {
            Answer::Pages(pages) if sound(&pages) => Ok(pages),
            Answer::Pages(_) => Err(invalid),
            Answer::Failed(reason) => {
                let known = REASONS.into_iter().find(|known| *known == reason);
                Err(known.map_or(invalid, broken))
            }
        }
    }
}

async fn ask(media: Media, bytes: &[u8]) -> Result<Vec<u8>, Failure> {
    let failed = |error: std::io::Error| {
        tracing::warn!(%error, "the reading process failed");
        unlucky("EXTRACTION_PROCESS_FAILED")
    };
    let mut copy = Command::new(std::env::current_exe().map_err(failed)?)
        .args([ORDER, media.as_str()])
        .env_clear()
        .current_dir("/")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .map_err(failed)?;
    let missing = unlucky("EXTRACTION_PROCESS_FAILED");
    let mut input = copy.stdin.take().ok_or(missing)?;
    let output = copy.stdout.take().ok_or(missing)?;
    let give = async move {
        // The copy may refuse the file before reading it all. Its answer says why.
        let _ = input.write_all(bytes).await;
        let _ = input.shutdown().await;
    };
    let mut answer = Vec::new();
    let mut output = output.take(MAX_ANSWER + 1);
    let ((), read) = tokio::join!(give, output.read_to_end(&mut answer));
    read.map_err(failed)?;
    if answer.len() as u64 > MAX_ANSWER {
        return Err(broken("EXTRACTION_OUTPUT_LIMIT"));
    }
    match copy.wait().await.map_err(failed)?.code() {
        Some(0) => Ok(answer),
        Some(TOO_SLOW) => Err(broken("EXTRACTION_TIMEOUT")),
        Some(TOO_BIG) => Err(broken("EXTRACTION_OUTPUT_LIMIT")),
        _ => Err(missing),
    }
}

fn sound(pages: &[Piece]) -> bool {
    (1..=MAX_PAGES).contains(&pages.len())
        && pages.iter().all(|page| {
            page.text.chars().count() <= MAX_PAGE_CHARS && !page.text.chars().any(unwanted)
        })
}

/// Reads one file and ends the process when Traza started this copy for that. Otherwise it does
/// nothing. Call it first in `main`, before opening the database or reading any setting.
pub fn answer_and_exit() {
    let mut arguments = std::env::args_os().skip(1);
    if arguments.next().is_none_or(|order| order != ORDER) {
        return;
    }
    let media = arguments.next().and_then(|media| Media::parse(media.to_str()?));
    let done = media.is_some_and(|media| restrict().is_ok() && answer(media).is_ok());
    std::process::exit(i32::from(!done));
}

fn answer(media: Media) -> std::io::Result<()> {
    std::panic::set_hook(Box::new(|_| {}));
    let mut bytes = Vec::new();
    std::io::stdin().take(inspect::MAX_BYTES as u64 + 1).read_to_end(&mut bytes)?;
    let work = std::thread::Builder::new().stack_size(STACK).spawn(move || read(media, &bytes))?;
    let failure = if media == Media::Pdf { "PDF_UNREADABLE" } else { "FILE_UNREADABLE" };
    let answer = match work.join().unwrap_or(Err(failure)) {
        Ok(pages) => Answer::Pages(pages),
        Err(reason) => Answer::Failed(reason.into()),
    };
    let mut output = std::io::stdout().lock();
    output.write_all(GREETING)?;
    serde_json::to_writer(&mut output, &answer)?;
    output.flush()
}

/// Limits this process before it touches the file.
fn restrict() -> std::io::Result<()> {
    use nix::sys::resource::{Resource, setrlimit};
    setrlimit(Resource::RLIMIT_CPU, MAX_CPU_SECONDS + 5, MAX_CPU_SECONDS + 5)?;
    setrlimit(Resource::RLIMIT_CORE, 0, 0)?;
    setrlimit(Resource::RLIMIT_FSIZE, 0, 0)?;
    // This one counts what is reserved, which is more than what is used.
    #[cfg(target_os = "linux")]
    setrlimit(Resource::RLIMIT_AS, 2 * MAX_MEMORY, 2 * MAX_MEMORY)?;
    std::thread::Builder::new().spawn(watch)?;
    Ok(())
}

/// The process also watches itself: some systems accept a limit of memory and ignore it, and
/// this way it can say which limit it reached.
fn watch() {
    use nix::sys::resource::{UsageWho, getrusage};
    let unit = if cfg!(target_vendor = "apple") { 1 } else { 1024 };
    let whole = |amount: i64| u64::try_from(amount).unwrap_or(0);
    loop {
        if let Ok(used) = getrusage(UsageWho::RUSAGE_SELF) {
            if whole(used.max_rss()) * unit > MAX_MEMORY {
                std::process::exit(TOO_BIG);
            }
            if whole(used.user_time().tv_sec() + used.system_time().tv_sec()) >= MAX_CPU_SECONDS {
                std::process::exit(TOO_SLOW);
            }
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

fn read(media: Media, bytes: &[u8]) -> Result<Vec<Piece>, &'static str> {
    let unreadable = "FILE_UNREADABLE";
    match media {
        Media::Pdf => {
            let pages = pdf::pages(bytes)?.into_iter();
            Ok(pages.map(|(text, whole)| piece(&clean(&text), whole)).collect())
        }
        Media::Word => word::word(bytes).map(|text| divide(&text)).ok_or(unreadable),
        Media::Excel => sheet::excel(bytes).map(|text| divide(&text)).ok_or(unreadable),
        Media::Csv | Media::Plain => {
            let text = inspect::plain_text(bytes).ok_or(unreadable)?;
            Ok(divide(&if media == Media::Csv { sheet::csv(&text) } else { text }))
        }
        Media::Png | Media::Jpeg => Err(unreadable),
    }
}

fn unwanted(c: char) -> bool {
    c.is_control() && !matches!(c, '\n' | '\t')
}

/// The words of a cell in one line. Tabs and line ends only separate cells and rows.
fn plain(cell: &str) -> String {
    let lines = cell.split(['\n', '\r', '\t', BREAK]).map(str::trim);
    lines.filter(|line| !line.is_empty()).collect::<Vec<_>>().join(" ")
}

/// Composed letters, one kind of line ending, one empty line at most and nothing invisible.
fn clean(text: &str) -> String {
    static BLANK: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"[ \t\u{a0}]+\n").expect("a valid pattern"));
    static GAP: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\n{3,}").expect("a valid pattern"));
    let text = text.replace("\r\n", "\n").replace('\r', "\n");
    let text: String = text.nfc().filter(|c| *c == BREAK || !unwanted(*c)).collect();
    GAP.replace_all(&BLANK.replace_all(&text, "\n"), "\n\n").into_owned()
}

fn piece(text: &str, whole: bool) -> Piece {
    let text = text.trim_end().trim_start_matches('\n');
    let cut = text.char_indices().nth(MAX_PAGE_CHARS).map(|(at, _)| at);
    Piece { text: text[..cut.unwrap_or(text.len())].into(), truncated: cut.is_some() || !whole }
}

/// Splits a text without pages of its own, at its page breaks and at whole lines.
fn divide(text: &str) -> Vec<Piece> {
    let mut parts = Vec::new();
    for page in clean(text).split(BREAK) {
        let mut rest = page.trim_end();
        while !rest.trim().is_empty() {
            let end = rest.char_indices().nth(MAX_PAGE_CHARS).map_or(rest.len(), |(at, _)| {
                rest[..at].rfind('\n').filter(|line| *line > 0).map_or(at, |line| line + 1)
            });
            parts.push(Piece { text: rest[..end].trim_end().into(), truncated: false });
            rest = &rest[end..];
        }
    }
    if parts.is_empty() {
        parts.push(Piece { text: String::new(), truncated: false });
    }
    if parts.len() > MAX_PAGES {
        parts.truncate(MAX_PAGES);
        parts[MAX_PAGES - 1].truncated = true;
    }
    parts
}
