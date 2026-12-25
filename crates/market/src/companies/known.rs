//! Companies already seen in this installation. They let a link or a case open a company again
//! without a new search, also while the public directories are switched off.

use traza_cases::work::is_candidate;
use traza_db::{Actor, Tx};
use traza_kit::{Error, Result, text::words};
use traza_net::lake::all;
use traza_web::{App, Caller};

use super::{
    described::{name_of, precedence},
    directory::{Company, Directory, Reading},
    search::{Answer, Asked, search},
};
use crate::portal::{self, refused, switched_off};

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

/// The last reading of one description, when there is one.
pub fn recall(tx: &Tx, id: &str) -> Result<Option<Company>> {
    let text: Option<String> =
        tx.one("SELECT payload_json FROM market_company WHERE candidate_id = ?", [id], |row| {
            row.get(0)
        })?;
    Ok(text.map(|text| serde_json::from_str(&text)).transpose()?)
}

/// Companies that answer what a person typed, remembered for later.
pub async fn look(app: &App, asked: &Asked) -> Result<Answer> {
    ask(app, asked).await?.nothing_read()
}

/// The same with why each directory failed, also when none of them answered.
pub async fn ask(app: &App, asked: &Asked) -> Result<Answer> {
    let answer = search(app, asked).await;
    let shown = answer.matches.iter().take(50).chain(&answer.suggestions);
    remember(app, shown.map(|item| &item.company))?;
    Ok(answer)
}

/// One description of a company by its identifier, read again when its directory answers.
///
/// While the directory is switched off the last reading is still good, and says its date.
pub async fn find(app: &App, id: &str) -> Result<Company> {
    match read_again(app, id).await {
        Err(error) if switched_off(&error) => recognise(app, id).await,
        found => found,
    }
}

/// The current description of a company in the directory it was chosen from.
///
/// A directory that no longer publishes that description is an error, because the company may
/// have changed its name or its number.
pub async fn read_again(app: &App, id: &str) -> Result<Company> {
    let company = recognise(app, id).await?;
    let wanted = company.directory.numbered(std::slice::from_ref(&company.nit));
    let read = company.directory.read(app, wanted, 200).await?;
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

/// Whether a description belongs to what this installation shows now. One that was made up for a
/// demonstration never stands for a real company.
fn of_now(app: &App, company: &Company) -> bool {
    company.sample == portal::sample(app.get(), company.directory.table())
}

/// What this installation already knows under an identifier, without asking any source.
pub async fn recognise(app: &App, id: &str) -> Result<Company> {
    if !is_candidate(id) {
        return Err(refused("DIRECTORY_CANDIDATE_INVALID", "candidate_id"));
    }
    let known = app.db.read(&actor(), |tx| recall(tx, id))?;
    if let Some(company) = known.filter(|company| of_now(app, company)) {
        return Ok(company);
    }
    for directory in Directory::ALL {
        if let Some(read) = whole(app, *directory).await?
            && let Some(company) = read.companies.into_iter().find(|item| item.candidate_id == id)
        {
            remember(app, [&company])?;
            return Ok(company);
        }
    }
    Err(unknown())
}

/// Every company of a directory that is stored here and small enough to read whole.
async fn whole(app: &App, directory: Directory) -> Result<Option<Reading>> {
    if portal::small(app, directory.table())?.is_none() {
        return Ok(None);
    }
    Ok(Some(directory.read(app, all([]), portal::SMALL as u32).await?))
}

/// The tax number behind an address, which carries either a number or an identifier.
pub async fn nit_of(app: &App, id: &str) -> Result<String> {
    match Asked::parse(id) {
        Ok(Asked::Nit(base)) => Ok(base),
        _ => Ok(recognise(app, id).await?.nit),
    }
}

/// Descriptions of a company kept from earlier readings, main one first. The ones of a directory
/// on pause stay out, because nobody trusts them until it opens again.
pub fn remembered(app: &App, nit: &str) -> Result<Vec<Company>> {
    let kept = app.db.read(&actor(), |tx| descriptions(tx, nit))?;
    let open = |company: &Company| portal::open(app, company.directory.table()).is_ok();
    Ok(kept.into_iter().filter(|company| open(company) && of_now(app, company)).collect())
}

fn descriptions(tx: &Tx, nit: &str) -> Result<Vec<Company>> {
    let texts: Vec<String> =
        tx.all("SELECT payload_json FROM market_company WHERE nit = ?", [nit], |row| row.get(0))?;
    let kept = texts.iter().map(|text| Ok(serde_json::from_str(text)?));
    let mut kept: Vec<Company> = kept.collect::<Result<_>>()?;
    kept.sort_by_cached_key(precedence);
    Ok(kept)
}

/// Notes that this workspace opened a company, to offer it again under the name its page gives.
pub fn opened(tx: &Tx, company: &Company, name: &str) -> Result<()> {
    tx.run(
        "INSERT INTO market_company_opened (tenant_id, nit, name, name_key, sample, opened_at)
         VALUES (?, ?, ?, ?, ?, ?)
         ON CONFLICT (tenant_id, nit) DO UPDATE SET name = excluded.name,
         name_key = excluded.name_key, sample = excluded.sample, opened_at = excluded.opened_at",
        (tx.tenant()?, &company.nit, name, words(name).join(" "), company.sample, tx.now().stamp()),
    )?;
    Ok(())
}

/// The same for a company chosen by one of its descriptions.
pub fn chosen(tx: &Tx, id: &str) -> Result<()> {
    let Some(company) = recall(tx, id)? else { return Ok(()) };
    let mut every = descriptions(tx, &company.nit)?;
    every.retain(|one| one.sample == company.sample);
    opened(tx, &company, name_of(&every).unwrap_or(&company.name))
}

/// The name a company had when this workspace opened it, for when no directory can tell.
pub fn name_then(caller: &Caller, nit: &str) -> Result<Option<String>> {
    let sample = portal::demonstration(caller.get());
    caller.read(|tx| {
        tx.one(
            "SELECT name FROM market_company_opened WHERE tenant_id = ? AND nit = ? AND sample = ?",
            (tx.tenant()?, nit, sample),
            |row| row.get(0),
        )
    })
}

/// A company this workspace opened before.
pub struct Opened {
    pub nit: String,
    pub name: String,
}

/// Latest companies opened here whose name or number contains a text.
pub fn recent(caller: &Caller, text: &str, limit: usize) -> Result<Vec<Opened>> {
    let sample = portal::demonstration(caller.get());
    let wanted = words(text).join(" ");
    let digits: String = text.chars().filter(char::is_ascii_digit).collect();
    let digits = if digits.len() >= 3 { digits } else { "-".into() };
    caller.read(|tx| {
        tx.all(
            "SELECT nit, name FROM market_company_opened
             WHERE tenant_id = ? AND sample = ? AND (instr(name_key, ?) > 0 OR instr(nit, ?) > 0)
             ORDER BY opened_at DESC LIMIT ?",
            (tx.tenant()?, sample, wanted, digits, limit as i64),
            |row| Ok(Opened { nit: row.get(0)?, name: row.get(1)? }),
        )
    })
}
