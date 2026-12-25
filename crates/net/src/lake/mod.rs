//! One way to ask any public table.
//!
//! A [`Select`] runs as SQL when the table is downloaded and as SoQL against the source when it
//! is not. Callers never notice, except that [`Evidence`] always says where the rows came from.

mod local;
mod query;
mod record;
mod sample;
mod versions;

use std::{path::PathBuf, sync::Arc, time::Duration};

use parking_lot::Mutex;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_kit::{At, Error, Result, sha256};
use url::Url;

pub use local::{Kind, Loader, LocalTable, Manifest};
pub use query::{
    Expr, Select, Term, all, any, between, eq, gt, gte, has, has_any, lt, lte, ne, null, one_of,
    starts,
};
pub use record::{Rec, known};
pub use versions::Version;

use crate::{Fetch, Net, http::Via};

/// National open data portal.
pub const PORTAL: &str = "www.datos.gov.co";
/// Largest answer that a question to the portal may bring.
pub const ANSWER_BYTES: usize = 48_000_000;

/// Where a set of rows came from. Kept beside every fact that uses them.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Evidence {
    pub dataset: String,
    /// Exact question that was asked.
    pub query: String,
    /// Address that repeats the question at the source.
    pub url: String,
    pub fetched_at: At,
    /// Digest of the exact answer.
    pub sha256: String,
    pub rows: usize,
    pub via: Via,
    /// False when the answer was cut at the requested limit.
    pub complete: bool,
}

#[derive(Debug, Clone)]
pub struct Rows {
    pub rows: Vec<Rec>,
    pub evidence: Evidence,
}

impl Rows {
    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }
    pub fn first(&self) -> Option<&Rec> {
        self.rows.first()
    }
}

impl<'a> IntoIterator for &'a Rows {
    type Item = &'a Rec;
    type IntoIter = std::slice::Iter<'a, Rec>;
    fn into_iter(self) -> Self::IntoIter {
        self.rows.iter()
    }
}

/// Description of a table as the portal publishes it today.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LiveSchema {
    pub dataset: String,
    pub name: String,
    pub updated_at: Option<At>,
    /// Licence the portal publishes the table under, such as `CC_40_BY_SA`.
    #[serde(default)]
    pub licence: Option<String>,
    /// Column field names and types, in order.
    pub columns: Vec<(String, String)>,
    pub fetched_at: At,
    pub sha256: String,
}

pub struct Lake {
    net: Arc<Net>,
    root: PathBuf,
    /// Optional application token. It raises the portal's rate limit.
    token: Option<String>,
    tables: local::Shelf,
    /// Held while the copy of a table that readers use changes.
    changing: Mutex<()>,
}

impl Lake {
    pub fn new(net: Arc<Net>, root: impl Into<PathBuf>, token: Option<String>) -> Self {
        let root = root.into();
        let tables = local::Shelf::new(root.clone());
        Self { net, root, token, tables, changing: Mutex::default() }
    }

    pub fn net(&self) -> &Arc<Net> {
        &self.net
    }

    /// The downloaded copy of a table, if this installation has one.
    pub fn local(&self, dataset: &str) -> Result<Option<Arc<LocalTable>>> {
        self.tables.get(dataset)
    }

    /// Every downloaded table.
    pub fn downloaded(&self) -> Result<Vec<Arc<LocalTable>>> {
        self.tables.all()
    }

    /// Starts writing a new copy of a table. It replaces the old one only when finished.
    pub fn loader(&self, manifest: Manifest) -> Result<Loader> {
        Loader::create(&self.root, manifest)
    }

    /// Finishes a copy. Readers use it at once, unless people accept the versions of the table.
    pub fn publish(&self, loader: Loader) -> Result<Arc<LocalTable>> {
        let _turn = self.changing.lock();
        let dataset = loader.manifest().dataset.clone();
        if self.holds(&dataset)? {
            return self.hold(&dataset, &loader.finish()?);
        }
        let dataset = loader.publish()?;
        self.tables.forget(&dataset);
        self.tables.get(&dataset)?.ok_or_else(|| Error::internal("published table missing"))
    }

    /// Throws a table away. Made-up versions of it go too, so none comes back as a real one.
    pub fn drop_table(&self, dataset: &str) -> Result<()> {
        let _turn = self.changing.lock();
        self.clear(dataset)?;
        self.tables.forget(dataset);
        let removed = local::remove(&self.root, dataset);
        // Somebody may have opened it again before its file was gone.
        self.tables.forget(dataset);
        removed
    }

    /// Answers a question from the downloaded table or from the source.
    pub async fn select(&self, select: &Select) -> Result<Rows> {
        if let Some(table) = self.tables.get(&select.table)? {
            return table.select(select);
        }
        self.remote(select).await
    }

    /// First column of the first row as a count.
    pub async fn count(&self, table: &str, filter: Option<Expr>) -> Result<(u64, Evidence)> {
        let mut select = Select::from(table).count("n").limit(1);
        select.filter = filter;
        let answer = self.select(&select).await?;
        let count = answer.first().and_then(|row| row.integer("n")).unwrap_or(0);
        Ok((count.max(0) as u64, answer.evidence))
    }

    async fn remote(&self, select: &Select) -> Result<Rows> {
        let mut url = Url::parse(&format!("https://{PORTAL}/resource/{}.json", select.table))
            .map_err(Error::internal)?;
        for (name, value) in select.soql() {
            url.query_pairs_mut().append_pair(&name, &value);
        }
        let mut fetch = Fetch::new(url.clone())
            .timeout(select.timeout)
            .fresh(select.fresh)
            .max_bytes(ANSWER_BYTES);
        if let Some(token) = &self.token {
            fetch = fetch.header("x-app-token", token);
        }
        let reply = self.net.get(fetch).await?;
        let rows: Vec<Map<String, Value>> = reply.json()?;
        Ok(Rows {
            evidence: Evidence {
                dataset: select.table.clone(),
                query: select.text(),
                url: url.into(),
                fetched_at: reply.fetched_at,
                sha256: reply.sha256,
                rows: rows.len(),
                via: reply.via,
                complete: rows.len() < select.limit as usize,
            },
            rows: rows.into_iter().map(Rec::new).collect(),
        })
    }

    /// Reads the table description from the portal. Descriptions are metadata, not records.
    pub async fn schema(&self, dataset: &str) -> Result<LiveSchema> {
        self.schema_within(dataset, 3600).await
    }

    /// Like [`Self::schema`], asking the portal again when the stored description is older than
    /// `seconds`. With zero, only what the portal says now counts.
    pub async fn schema_within(&self, dataset: &str, seconds: u64) -> Result<LiveSchema> {
        #[derive(Deserialize)]
        #[serde(rename_all = "camelCase")]
        struct View {
            name: String,
            rows_updated_at: Option<i64>,
            license_id: Option<String>,
            #[serde(default)]
            columns: Vec<ViewColumn>,
        }
        #[derive(Deserialize)]
        #[serde(rename_all = "camelCase")]
        struct ViewColumn {
            field_name: String,
            data_type_name: String,
        }
        let url = Url::parse(&format!("https://{PORTAL}/api/views/{dataset}.json"))
            .map_err(Error::internal)?;
        let mut fetch = Fetch::new(url).fresh(seconds).max_bytes(8_000_000);
        fetch.stale = seconds > 0;
        if let Some(token) = &self.token {
            fetch = fetch.header("x-app-token", token);
        }
        let reply = self.net.get(fetch).await?;
        let view: View = reply.json()?;
        Ok(LiveSchema {
            dataset: dataset.into(),
            name: view.name,
            updated_at: view
                .rows_updated_at
                .and_then(|at| chrono::DateTime::from_timestamp(at, 0).map(At::new)),
            licence: view.license_id,
            columns: view
                .columns
                .into_iter()
                .filter(|column| !column.field_name.starts_with(':'))
                .map(|column| (column.field_name, column.data_type_name))
                .collect(),
            fetched_at: reply.fetched_at,
            sha256: reply.sha256,
        })
    }

    /// One page of a complete download, in stable row order. Needs [`crate::Access::Bulk`].
    pub async fn page(
        &self,
        dataset: &str,
        columns: &[String],
        after: Option<&str>,
        size: u32,
    ) -> Result<(Vec<Map<String, Value>>, String)> {
        let mut url = Url::parse(&format!("https://{PORTAL}/resource/{dataset}.json"))
            .map_err(Error::internal)?;
        let listed =
            std::iter::once(":id").chain(columns.iter().map(String::as_str)).collect::<Vec<_>>();
        {
            let mut query = url.query_pairs_mut();
            query.append_pair("$select", &listed.join(","));
            if let Some(after) = after {
                query.append_pair("$where", &format!(":id > '{}'", after.replace('\'', "''")));
            }
            query.append_pair("$order", ":id").append_pair("$limit", &size.to_string());
        }
        let mut fetch = Fetch::new(url).bulk().max_bytes(400_000_000);
        fetch.timeout = Duration::from_secs(300);
        if let Some(token) = &self.token {
            fetch = fetch.header("x-app-token", token);
        }
        let reply = self.net.get(fetch).await?;
        Ok((reply.json()?, sha256(&reply.bytes)))
    }
}
