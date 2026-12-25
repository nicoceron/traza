//! Complete copies of a table. One takes minutes or hours, so it continues where it stopped, and
//! once it is whole only the rows that changed are asked for. Readers stay on the last good copy
//! until the new one is finished and counted.

use std::{sync::Arc, time::Duration};

use bytes::Bytes;
use chrono::TimeDelta;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use tokio::task::spawn_blocking;
use traza_kit::{At, Error, Result};
use url::Url;

use super::{
    Kind, Lake, LiveSchema, LocalTable, PORTAL,
    draft::{Draft, State},
};
use crate::Fetch;

/// Names that the portal gives to the identifier of a row and to its last change.
pub(super) const ID: &str = ":id";
pub(super) const STAMP: &str = ":updated_at";

/// Rows uploaded together are not all stamped at the same instant.
const MARGIN: TimeDelta = TimeDelta::hours(1);
/// Deletions leave no stamp, so the whole table is read again after these days.
const WHOLE: TimeDelta = TimeDelta::days(30);
/// Passes over the changes that arrive while a copy is being made.
const PASSES: usize = 3;
/// Rows out of every thousand that may be missing or left over while a table changes.
const TOLERANCE: u64 = 1;
/// Seconds before asking again for a page that failed.
const WAITS: [u64; 4] = [5, 30, 120, 300];
const CHANGING: &str = "SOURCE_CHANGING";

/// What to bring from a table and how to keep it.
#[derive(Debug, Clone)]
pub struct Order {
    pub dataset: String,
    pub name: String,
    pub columns: Vec<(String, Kind)>,
    pub parts: Vec<Part>,
    /// Columns that stay in the portal.
    pub excluded: Vec<String>,
    /// Columns that find a row, and columns where people look for words.
    pub index: Vec<String>,
    pub words: Vec<String>,
    /// Rows of each request.
    pub page: u32,
    /// Whether the licence that the portal declares today still allows it.
    pub allowed: fn(Option<&str>) -> bool,
}

/// Rows that are asked together.
#[derive(Debug, Clone, Serialize)]
pub struct Part {
    pub columns: Vec<String>,
    /// Which rows, in the language of the portal.
    pub filter: Option<String>,
    /// Column that must hold the number of a company. Any other row is not kept, whatever the
    /// portal answers.
    pub company: Option<String>,
}

/// How a complete copy was made. It travels inside its file.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Made {
    /// Digest of the columns and rows that were asked.
    order: String,
    /// When the table began to be read from beginning to end.
    pub whole_at: At,
    /// Rows of the portal that were not kept, because they do not name a company.
    pub left_out: u64,
    /// Columns that are empty unless the row is of a company.
    pub guarded: Vec<String>,
    index: Vec<String>,
    pub words: Vec<String>,
}

impl Order {
    /// The columns of the copy. Each row keeps the name and the date that the portal gave it.
    pub(super) fn stored(&self) -> Vec<(String, Kind)> {
        let own = [(ID.to_owned(), Kind::Text), (STAMP.to_owned(), Kind::Date)];
        own.into_iter().chain(self.columns.iter().cloned()).collect()
    }

    /// Changes when a copy made before cannot be continued.
    pub(super) fn digest(&self) -> String {
        traza_kit::digest(&(&self.columns, &self.parts))
    }

    /// Columns that some rows leave empty because nothing proves that they are of a company.
    fn guarded(&self) -> Vec<String> {
        let everywhere = |name: &String| self.parts.iter().all(|part| part.columns.contains(name));
        self.columns
            .iter()
            .map(|(name, _)| name)
            .filter(|name| !everywhere(name))
            .cloned()
            .collect()
    }

    pub(super) fn made(&self, whole_at: At, left_out: u64) -> Made {
        Made {
            order: self.digest(),
            whole_at,
            left_out,
            guarded: self.guarded(),
            index: self.index.clone(),
            words: self.words.clone(),
        }
    }

    /// Refuses a table that is no longer the one that was studied.
    fn verify(&self, today: &LiveSchema) -> Result<()> {
        if !(self.allowed)(today.licence.as_deref()) {
            return Err(Error::unavailable(
                "SOURCE_LICENSE_CHANGED",
                "Su publicador cambió la licencia. No llegan más filas hasta revisarla.",
            ));
        }
        let changed: Vec<&str> = self
            .columns
            .iter()
            .filter(|(name, kind)| {
                let found = today.columns.iter().find(|(other, _)| other == name);
                found.is_none_or(|(_, kind_now)| Kind::of(kind_now) != *kind)
            })
            .map(|(name, _)| name.as_str())
            .collect();
        if changed.is_empty() {
            return Ok(());
        }
        Err(Error::unavailable(
            "SOURCE_COLUMNS_CHANGED",
            format!("El portal quitó o cambió estas columnas: {}.", changed.join(", ")),
        ))
    }
}

impl LocalTable {
    /// Whether a complete copy still says what the table says today.
    fn current(&self, order: &Order, today: &LiveSchema) -> bool {
        today.updated_at.is_some()
            && self.manifest.source_updated_at == today.updated_at
            && self
                .made
                .as_ref()
                .is_some_and(|made| *made == order.made(made.whole_at, made.left_out))
    }

    /// Whether the rows that changed are enough to renew it.
    fn renewable(&self, order: &Order) -> bool {
        self.manifest.source_updated_at.is_some()
            && self.made.as_ref().is_some_and(|made| {
                made.order == order.digest() && At::now() - made.whole_at < WHOLE
            })
    }
}

impl Lake {
    /// Brings a table, or what changed in it since its last copy. `heard` receives how many rows
    /// the copy has after each page. A copy that stops halfway goes on the next time.
    pub async fn bring(&self, order: &Arc<Order>, heard: impl Fn(u64)) -> Result<()> {
        let today = self.schema_within(&order.dataset, 0).await?;
        order.verify(&today)?;
        // A damaged copy is worth nothing, so the table comes again.
        let copy = self.newest(&order.dataset).ok().flatten();
        if copy.as_ref().is_some_and(|copy| copy.current(order, &today)) {
            return Ok(());
        }
        let draft = self.draft(order, copy, today).await?;
        let renews = draft.renews();
        match self.complete(order, draft, &heard).await {
            // Rows were deleted, or the whole table was replaced, and changes do not show it.
            Err(error) if renews && error.is(CHANGING) => {
                let today = self.schema_within(&order.dataset, 0).await?;
                let draft = self.draft(order, None, today).await?;
                self.complete(order, draft, &heard).await
            }
            done => done,
        }
    }

    /// The copy that was left halfway, a duplicate of the last good one or an empty one.
    async fn draft(
        &self,
        order: &Arc<Order>,
        copy: Option<Arc<LocalTable>>,
        today: LiveSchema,
    ) -> Result<Draft> {
        let (root, order) = (self.root.clone(), order.clone());
        blocking(move || {
            if let Some(draft) = Draft::resume(&root, &order)? {
                return Ok(draft);
            }
            match copy.filter(|copy| copy.renewable(&order)) {
                Some(copy) => Draft::renew(&root, &order, &copy, &today),
                None => Draft::start(&root, &order, &today),
            }
        })
        .await
    }

    /// Brings what is left and gives the copy to its readers, once its rows are counted.
    async fn complete(&self, order: &Arc<Order>, draft: Draft, heard: &impl Fn(u64)) -> Result<()> {
        let draft = self.fill(order, draft, heard).await?;
        let counted = draft.counted();
        let expected = if draft.replaced() { Some(0) } else { self.how_many(order).await? };
        let gap = expected.map_or(0, |expected| expected.abs_diff(counted));
        if gap * 1000 > expected.unwrap_or(0) * TOLERANCE {
            tracing::warn!(dataset = order.dataset, counted, ?expected, "copy does not add up");
            blocking(move || draft.discard()).await?;
            return Err(Error::unavailable(
                CHANGING,
                "La tabla cambió mientras la copiábamos y las filas no cuadran.",
            ));
        }
        let wanted = order.clone();
        let finished = blocking(move || draft.finish(&wanted, expected)).await?;
        let table = self.put(&order.dataset, &finished)?;
        tracing::info!(dataset = order.dataset, rows = table.manifest.rows, "copy finished");
        Ok(())
    }

    /// Reads every page that is left, and then what changed in the meantime.
    async fn fill(
        &self,
        order: &Arc<Order>,
        mut draft: Draft,
        heard: &impl Fn(u64),
    ) -> Result<Draft> {
        for pass in 1.. {
            while let Some(part) = order.parts.get(draft.state.part) {
                let page = self.page(order, part, &draft.state).await?;
                let wanted = order.clone();
                draft = blocking(move || draft.add(&wanted, &page)).await?;
                heard(draft.kept());
            }
            let today = self.schema_within(&order.dataset, 0).await?;
            order.verify(&today)?;
            let still = today.updated_at == draft.state.revision;
            if still || draft.replaced() || pass == PASSES {
                break;
            }
            draft = blocking(move || draft.again(&today)).await?;
        }
        Ok(draft)
    }

    /// The next page, asked again a few times when the portal fails.
    async fn page(&self, order: &Order, part: &Part, state: &State) -> Result<Bytes> {
        let since = state.since.map(|since| since - MARGIN);
        let filter: Vec<String> = [
            part.filter.clone(),
            since.map(|since| format!("{STAMP} >= '{}'", since.format("%Y-%m-%dT%H:%M:%S.000"))),
            state.after.as_ref().map(|after| format!("{ID} > '{}'", after.replace('\'', "''"))),
        ]
        .into_iter()
        .flatten()
        .collect();
        let select = [ID, STAMP].into_iter().chain(part.columns.iter().map(String::as_str));
        let mut query = vec![("$select", select.collect::<Vec<_>>().join(","))];
        if !filter.is_empty() {
            query.push(("$where", filter.join(" and ")));
        }
        query.extend([("$order", ID.to_owned()), ("$limit", order.page.to_string())]);
        for wait in WAITS {
            match self.ask(&order.dataset, &query, 300).await {
                Err(error) if error.retryable() && !error.is("LIVE_DATA_OFF") => {
                    tokio::time::sleep(Duration::from_secs(wait)).await;
                }
                answer => return answer,
            }
        }
        self.ask(&order.dataset, &query, 300).await
    }

    /// Rows that the portal counts now. The largest tables sometimes take too long to count, and
    /// then nobody knows.
    async fn how_many(&self, order: &Order) -> Result<Option<u64>> {
        let mut total = 0;
        for part in &order.parts {
            let mut query = vec![("$select", "count(*) as n".to_owned())];
            query.extend(part.filter.clone().map(|filter| ("$where", filter)));
            let answer = match self.ask(&order.dataset, &query, 600).await {
                Err(error) if error.is("LIVE_DATA_OFF") || !error.retryable() => return Err(error),
                Err(_) => return Ok(None),
                Ok(answer) => answer,
            };
            let rows: Vec<Map<String, Value>> = serde_json::from_slice(&answer)?;
            let counted = rows.first().and_then(|row| row.get("n")?.as_str()?.parse::<u64>().ok());
            let Some(counted) = counted else { return Ok(None) };
            total += counted;
        }
        Ok(Some(total))
    }

    async fn ask(&self, dataset: &str, query: &[(&str, String)], seconds: u64) -> Result<Bytes> {
        let url = format!("https://{PORTAL}/resource/{dataset}.json");
        let url = Url::parse_with_params(&url, query).map_err(Error::internal)?;
        let mut fetch = Fetch::new(url).bulk().max_bytes(400_000_000).timeout(seconds);
        if let Some(token) = &self.token {
            fetch = fetch.header("x-app-token", token);
        }
        Ok(self.net.get(fetch).await?.bytes)
    }
}

/// Work with files and long answers, away from the people who are waiting for a page.
async fn blocking<T: Send + 'static>(
    work: impl FnOnce() -> Result<T> + Send + 'static,
) -> Result<T> {
    spawn_blocking(work).await.map_err(Error::internal)?
}
