//! What Supersociedades publishes about the 10.000 largest companies, by number or by a piece
//! of the name. It is one publication and not a registry of every company.

use std::collections::BTreeSet;

use serde_json::{Value, json};
use traza_kit::{Result, digest};
use traza_net::{
    Rec, Select, Via,
    lake::{eq, has},
};
use traza_source::capability;
use traza_web::App;

use crate::portal::{self, FRESH, LARGE, kept, refused, whole};

const VERSION: &str = "supersoc-organization-lookup/1";
/// Rows of one answer. One more is asked for, to know whether some are missing.
const LIMIT: usize = 100;

/// How the publication is asked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Wanted {
    /// Nine digits, without the check digit.
    Nit(String),
    /// Any piece of the name.
    Name(String),
}

impl Wanted {
    pub fn nit(value: &str) -> Result<Self> {
        let value = value.trim();
        let nine = value.len() == 9 && value.bytes().all(|b| b.is_ascii_digit());
        if !nine || value.starts_with('0') {
            return Err(refused("LOOKUP_NIT_INVALID", "value"));
        }
        Ok(Self::Nit(value.to_owned()))
    }

    pub fn name(value: &str) -> Result<Self> {
        let value = value.trim();
        let plain = value.chars().all(|c| c.is_alphanumeric() || " .,&'()-".contains(c));
        let long = (3..=120).contains(&value.chars().count());
        if !plain || !long || !value.chars().any(char::is_alphabetic) {
            return Err(refused("LOOKUP_QUERY_INVALID", "value"));
        }
        Ok(Self::Name(value.to_owned()))
    }

    fn select(&self) -> Select {
        let filter = match self {
            Self::Nit(nit) => eq("nit", nit.parse::<i64>().unwrap_or_default()),
            Self::Name(name) => has("raz_n_social", name),
        };
        Select::from(LARGE)
            .columns([
                "nit",
                "raz_n_social",
                "departamento_domicilio",
                "ciudad_domicilio",
                "ciiu",
                "a_o_de_corte",
            ])
            .filter(filter)
            .desc("a_o_de_corte")
            .asc("nit")
            .asc("raz_n_social")
            .limit(LIMIT as u32 + 1)
            .fresh(FRESH)
    }
}

/// `organizations.lookup`: every published row, without joining different names or years.
pub async fn largest(app: &App, wanted: &Wanted) -> Result<Value> {
    let select = wanted.select();
    let rows = portal::read_for(app, capability::LOOKUP, &select)
        .await
        .map_err(|error| portal::renamed(error, "ORGANIZATION_READS_DISABLED", "LOOKUP"))?;
    let mut seen = BTreeSet::new();
    let observations: Vec<Value> = rows
        .rows
        .iter()
        .take(LIMIT)
        .filter_map(observation)
        .filter(|row| seen.insert(row.to_string()))
        .collect();
    let body: Vec<_> = rows.rows.iter().map(Rec::map).collect();
    let (sha256, bytes) = kept(&body);
    let projection = digest(&observations);
    Ok(json!({
        "version": VERSION,
        "observations": observations,
        "source_rows": rows.rows.len(),
        "truncated": rows.rows.len() > LIMIT,
        "coverage": "supersoc_publication_only_not_all_companies",
        "auto_merge": false,
        "scratch_removed": true,
        "cache_status": if rows.evidence.via == Via::Live { "fetched" } else { "reused" },
        "evidence": {
            "source_url": format!("https://{}/resource/{LARGE}.json", traza_net::lake::PORTAL),
            "query": select.soql(),
            "retrieved_at": rows.evidence.fetched_at,
            "source_body_sha256": sha256,
            "source_bytes": bytes,
            "projection_sha256": projection,
            "normalization_version": VERSION,
            "retention": "organization_projection_only",
        },
    }))
}

fn observation(row: &Rec) -> Option<Value> {
    let nit = whole(row.text("nit")?).filter(|nit| nit.len() == 9)?;
    Some(json!({
        "name": row.text("raz_n_social")?,
        "nit": nit,
        "source_year": row.integer("a_o_de_corte"),
        "ciiu_literal": row.text("ciiu"),
        "department_label": row.text("departamento_domicilio"),
        "municipality_label": row.text("ciudad_domicilio"),
        "identifier_scheme": "NIT_CO_BASE",
        "identity_status": "source_observation_not_canonical",
    }))
}
