//! Companies already seen in this installation. They let a link or a case open a company again
//! without a new search, also while the public directories are switched off.

use traza_cases::work::is_candidate;
use traza_db::{Actor, Tx};
use traza_kit::{Error, Result, text::words};
use traza_net::Lake;
use traza_web::App;

use super::{
    directory::{Company, Directory, Reading},
    search::{Answer, Asked, by_nit, search},
};
use crate::portal::refused;

/// Largest local table that is worth reading whole to recognise one description.
const SMALL_TABLE: u64 = 60_000;

fn actor() -> Actor {
    Actor::system("company-directory")
}

fn unknown() -> Error {
    Error::missing(
        "DIRECTORY_CANDIDATE_NOT_FOUND",
        "Esa empresa ya no está en el directorio. Búscala de nuevo.",
    )
}

/// Keeps what a search showed, so that its results can be opened later.
pub fn remember<'a>(app: &App, companies: impl IntoIterator<Item = &'a Company>) -> Result<()> {
    let companies: Vec<&Company> = companies.into_iter().collect();
    if companies.is_empty() {
        return Ok(());
    }
    app.db.write(&actor(), |tx| {
        for company in companies {
            tx.run(
                "INSERT INTO market_company (candidate_id, nit, read_at, payload_json)
                 VALUES (?, ?, ?, ?)
                 ON CONFLICT (candidate_id) DO UPDATE
                 SET read_at = excluded.read_at, payload_json = excluded.payload_json
                 WHERE excluded.read_at > market_company.read_at",
                (
                    &company.candidate_id,
                    &company.nit,
                    company.observed_at.stamp(),
                    serde_json::to_string(company)?,
                ),
            )?;
        }
        Ok(())
    })
}

fn recall(tx: &Tx, id: &str) -> Result<Option<Company>> {
    let text: Option<String> =
        tx.one("SELECT payload_json FROM market_company WHERE candidate_id = ?", [id], |row| {
            row.get(0)
        })?;
    Ok(text.map(|text| serde_json::from_str(&text)).transpose()?)
}

/// Companies that answer what a person typed, remembered for later.
pub async fn look(app: &App, asked: &Asked) -> Result<Answer> {
    let answer = search(app.get::<Lake>(), asked).await.nothing_read()?;
    let shown = answer.matches.iter().take(50).chain(&answer.suggestions);
    remember(app, shown.map(|item| &item.company))?;
    Ok(answer)
}

/// One description of a company by its identifier, read again when its directory answers.
///
/// While the directory is switched off the last reading is still good, and says its date.
/// A directory that no longer publishes that description is an error, because the company may
/// have changed its name or its number.
pub async fn find(app: &App, id: &str) -> Result<Company> {
    let company = recognise(app, id).await?;
    let wanted = company.directory.numbered(std::slice::from_ref(&company.nit));
    let read = company.directory.read(app.get::<Lake>(), wanted, 200).await;
    match read {
        Ok(read) => {
            let current = read.companies.into_iter().find(|found| found.candidate_id == id);
            let current = current.ok_or_else(|| {
                Error::conflict(
                    "DIRECTORY_CANDIDATE_MISMATCH",
                    "El directorio ya no describe así a esa empresa. Búscala de nuevo por su NIT.",
                )
            })?;
            remember(app, [&current])?;
            Ok(current)
        }
        Err(error) if crate::portal::switched_off(&error) => Ok(company),
        Err(error) => Err(error),
    }
}

/// What this installation already knows under an identifier, without asking any source.
pub async fn recognise(app: &App, id: &str) -> Result<Company> {
    if !is_candidate(id) {
        return Err(refused("DIRECTORY_CANDIDATE_INVALID", "candidate_id"));
    }
    if let Some(company) = app.db.read(&actor(), |tx| recall(tx, id))? {
        return Ok(company);
    }
    for directory in Directory::ALL {
        if let Some(read) = whole(app.get::<Lake>(), *directory).await?
            && let Some(company) = read.companies.into_iter().find(|item| item.candidate_id == id)
        {
            remember(app, [&company])?;
            return Ok(company);
        }
    }
    Err(unknown())
}

/// Every company of a directory that is stored here and small enough to read whole.
async fn whole(lake: &Lake, directory: Directory) -> Result<Option<Reading>> {
    let small = |rows: u64| rows <= SMALL_TABLE;
    match lake.local(directory.table())? {
        Some(table) if small(table.manifest.rows) => {
            let every = traza_net::lake::all([]);
            Ok(Some(directory.read(lake, every, SMALL_TABLE as u32).await?))
        }
        _ => Ok(None),
    }
}

/// The tax number behind an address, which carries either a number or an identifier.
pub async fn nit_of(app: &App, id: &str) -> Result<String> {
    match Asked::parse(id) {
        Ok(Asked::Nit(base)) => Ok(base),
        _ => Ok(recognise(app, id).await?.nit),
    }
}

/// Every description of one company, or the remembered ones while the directories are off.
pub async fn describe(app: &App, nit: &str) -> Result<Answer> {
    let answer = by_nit(app.get::<Lake>(), nit).await;
    remember(app, answer.matches.iter().map(|item| &item.company))?;
    Ok(answer)
}

/// Descriptions of a company kept from earlier readings.
pub fn remembered(app: &App, nit: &str) -> Result<Vec<Company>> {
    let texts: Vec<String> = app.db.read(&actor(), |tx| {
        tx.all(
            "SELECT payload_json FROM market_company WHERE nit = ? ORDER BY candidate_id",
            [nit],
            |row| row.get(0),
        )
    })?;
    texts.iter().map(|text| Ok(serde_json::from_str(text)?)).collect()
}

/// Notes that this workspace opened a company, to offer it again.
pub fn opened(tx: &Tx, nit: &str, name: &str) -> Result<()> {
    tx.run(
        "INSERT INTO market_company_opened (tenant_id, nit, name, name_key, opened_at)
         VALUES (?, ?, ?, ?, ?)
         ON CONFLICT (tenant_id, nit) DO UPDATE
         SET name = excluded.name, name_key = excluded.name_key, opened_at = excluded.opened_at",
        (tx.tenant()?, nit, name, words(name).join(" "), tx.now().stamp()),
    )?;
    Ok(())
}

/// A company this workspace opened before.
pub struct Opened {
    pub nit: String,
    pub name: String,
}

/// Latest companies opened here whose name or number contains a text.
pub fn recent(tx: &Tx, text: &str, limit: usize) -> Result<Vec<Opened>> {
    let wanted = words(text).join(" ");
    let digits: String = text.chars().filter(char::is_ascii_digit).collect();
    let digits = if digits.len() >= 3 { digits } else { "-".into() };
    tx.all(
        "SELECT nit, name FROM market_company_opened
         WHERE tenant_id = ? AND (instr(name_key, ?) > 0 OR instr(nit, ?) > 0)
         ORDER BY opened_at DESC LIMIT ?",
        (tx.tenant()?, wanted, digits, limit as i64),
        |row| Ok(Opened { nit: row.get(0)?, name: row.get(1)? }),
    )
}
