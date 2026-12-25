//! Companies and people that cannot win contracts paid by the World Bank, in JSON.

use chrono::Datelike;
use serde::Deserialize;
use serde_json::Value;
use traza_kit::{Error, Result};

use super::entry::{Entry, day};

pub const FILE: &str = "https://apigwext.worldbank.org/dvsvc/v1.0/json/APPLICATION/ADOBE_EXPRNCE_MGR/FIRM/SANCTIONED_FIRM";

/// The bank writes this year when a sanction has no end.
const NO_END: i32 = 2900;

#[derive(Deserialize)]
struct Answer {
    response: Response,
}

#[derive(Deserialize)]
struct Response {
    #[serde(rename = "ZPROCSUPP")]
    firms: Vec<Firm>,
}

#[derive(Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
struct Firm {
    /// A number or text, depending on the day.
    supp_id: Value,
    supp_name: Option<String>,
    country_name: Option<String>,
    debar_from_date: Option<String>,
    debar_to_date: Option<String>,
    debar_reason: Option<String>,
}

pub fn read(body: &[u8]) -> Result<Vec<Entry>> {
    let answer: Answer = serde_json::from_slice(body).map_err(|error| {
        tracing::warn!(%error, "the World Bank publication has another shape");
        Error::unavailable(
            "WORLD_BANK_FORMAT_INVALID",
            "La lista cambió de formato y Traza no la puede leer.",
        )
    })?;
    let entries: Vec<Entry> = answer.response.firms.into_iter().filter_map(entry).collect();
    if entries.is_empty() {
        return Err(Error::unavailable(
            "WORLD_BANK_EMPTY_PUBLICATION",
            "La fuente entregó una lista vacía.",
        ));
    }
    Ok(entries)
}

fn entry(firm: Firm) -> Option<Entry> {
    let said = |text: Option<String>| {
        text.map(|text| text.trim().to_owned()).filter(|text| !text.is_empty())
    };
    let id = match firm.supp_id {
        Value::String(text) => text,
        Value::Number(number) => number.to_string(),
        _ => return None,
    };
    let mut entry = Entry::new(id, said(firm.supp_name)?);
    entry.reason = said(firm.debar_reason);
    entry.country = said(firm.country_name);
    entry.since = said(firm.debar_from_date);
    entry.until =
        said(firm.debar_to_date).and_then(|text| day(&text)).filter(|day| day.year() < NO_END);
    Some(entry)
}
