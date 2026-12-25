//! Plans, processes and contracts of the State whose description has the words that somebody
//! wrote.

use chrono::NaiveDate;
use traza_cases::buyer::{BuyerScope, Observation, Phase, Snapshot};
use traza_kit::{At, Error, Result, Str, nit};
use traza_market::buyers::discover;
use traza_territory::places::{self, Level};
use traza_web::App;

use super::{Claim, size, unknown};
use crate::{
    observe::{Draft, Entity, EntityKind, Fact, Geography, Kind, Locator, Relation, SAMPLE},
    run::turn::Outcome,
};

pub async fn read(app: &App, claim: &Claim) -> Result<Outcome> {
    let short = |name: &str| claim.maybe(name).map(Str::new).transpose();
    let scope = BuyerScope {
        stage: Phase::parse(claim.text("stage")?).ok_or_else(|| unknown("stage"))?,
        term: Str::new(claim.text("term")?).map_err(Error::internal)?,
        year: claim.year()?,
        department: short("department").map_err(Error::internal)?,
        limit: claim.room() as u8,
        order: None,
        window_start: None,
        page: None,
        revision: None,
    };
    let found = discover(app, &scope).await?;
    let snapshot = &found.snapshot;
    let read = Read {
        snapshot,
        at: At::parse(&snapshot.observed_at).ok_or_else(|| unknown("reading time"))?,
        sample: snapshot.limitations.iter().any(|limit| limit == SAMPLE),
    };
    let rows = snapshot.rows.iter().take(claim.room()).map(|row| read.record(row));
    let first = read.search(claim, found.cache_state);
    let drafts: Vec<Draft> = std::iter::once(first).chain(rows).collect();
    let calls = if found.cache_state == "fetched" { 3 } else { 0 };
    let gap = snapshot.truncated.then_some("RESULT_TRUNCATED");
    Ok(Outcome::found(drafts, gap).read(calls, snapshot.returned_count, size(snapshot)))
}

/// What the source calls each record, in the singular and in the middle of a sentence.
pub const fn name_of(stage: Phase) -> &'static str {
    match stage {
        Phase::Plans => "Plan de compra",
        Phase::Processes => "Proceso",
        Phase::Contracts => "Contrato",
    }
}

/// What the source calls the two dates of a record.
const fn dates(stage: Phase) -> [&'static str; 2] {
    match stage {
        Phase::Plans => ["Inicio esperado", "Recepción esperada"],
        Phase::Processes => ["Fecha de publicación", "Recepción de ofertas"],
        Phase::Contracts => ["Fecha de firma", "Fecha de fin"],
    }
}

const fn title(stage: Phase) -> &'static str {
    match stage {
        Phase::Plans => "Planes de compra publicados en SECOP II",
        Phase::Processes => "Procesos publicados en SECOP II",
        Phase::Contracts => "Contratos registrados en SECOP II",
    }
}

struct Read<'a> {
    snapshot: &'a Snapshot,
    at: At,
    sample: bool,
}

impl Read<'_> {
    fn locator(&self, record: &str) -> Locator {
        let source = format!("socrata:{}", self.snapshot.dataset_id);
        let mut locator = Locator::new(source, &self.snapshot.source_revision, self.at, record)
            .url(self.snapshot.source_url.clone());
        locator.query_sha256 = Some(self.snapshot.query_sha256.clone());
        locator
    }

    fn search(&self, claim: &Claim, cache: &str) -> Draft {
        let (snapshot, scope) = (self.snapshot, &self.snapshot.scope);
        let place = claim.maybe("department_name").unwrap_or("Todo el país");
        let mut locator = self.locator(&snapshot.snapshot_id);
        locator.content_sha256 = Some(snapshot.projection_sha256.clone());
        let mut draft = Draft::new(Kind::PurchaseSearch, title(scope.stage), locator)
            .facts([
                Fact::text("query", "Palabras que se buscaron", Some(&scope.term)),
                Fact::text("stage", "Qué se buscó", Some(scope.stage.as_str())),
                Fact::number("year", "Año", Some(scope.year), ""),
                Fact::text("department", "Dónde", Some(place)),
                Fact::number(
                    "returned_count",
                    "Registros encontrados",
                    Some(snapshot.returned_count),
                    "",
                ),
                Fact::flag("truncated", "Había más", snapshot.truncated),
                Fact::text("date_basis", "Fecha que se usó", Some(&snapshot.date_basis)),
                Fact::text("cache_state", "Lectura", Some(cache)),
            ])
            .limits([
                "Busca las palabras tal como las escribiste en la descripción de cada registro.",
                "Un proceso o un contrato que aparece aquí puede estar cerrado o cambiado hoy.",
            ])
            .sample(self.sample);
        draft.period = Some(scope.year.to_string());
        draft.geography = scope
            .department
            .as_deref()
            .and_then(places::get)
            .map(|place| Geography::department(place, "Departamento de la entidad que compra"));
        draft
    }

    fn record(&self, row: &Observation) -> Draft {
        let stage = self.snapshot.scope.stage;
        let mut locator = self.locator(&row.source_row_id).content(row);
        if let Some(url) = &row.source_url {
            locator = locator.url(url.clone());
        }
        let date = row.reference_date.as_deref();
        let [from, until] = dates(stage);
        let buyer = Buyer {
            name: &row.buyer_name,
            nit: row.buyer_identifier.as_deref(),
            department: row.buyer_department.as_deref(),
        };
        let record = format!("record:{}:{}", self.snapshot.dataset_id, row.source_row_id);
        let mut draft = Draft::new(Kind::Purchase, &row.record_id, locator)
            .facts([
                Fact::text("buyer_name", "Entidad que compra", Some(&row.buyer_name)),
                Fact::text("buyer_city", "Ciudad", row.buyer_city.as_ref()),
                Fact::text("description", "Descripción", Some(&row.description)),
                Fact::text("classification", "Código UNSPSC", row.classification.as_ref()),
                Fact::text("source_status", "Estado en SECOP II", row.source_status.as_ref()),
                Fact::text("reference_date", from, date),
                Fact::text("end_date", until, row.end_date.as_ref()),
            ])
            .limits(["Coincide con las palabras. No dice si todavía está abierto ni si te sirve."])
            .sample(self.sample);
        draft.period = Some(self.snapshot.scope.year.to_string());
        draft.event_date = date.and_then(day);
        buyer.of(&mut draft, &record, &format!("{} {}", name_of(stage), row.record_id));
        draft
    }
}

/// The entity that a public record names as the one that buys.
pub struct Buyer<'a> {
    pub name: &'a str,
    pub nit: Option<&'a str>,
    pub department: Option<&'a str>,
}

impl Buyer<'_> {
    /// Ties a record to its buyer. The source says so in the same row, so nobody infers it.
    pub fn of(&self, draft: &mut Draft, key: &str, record: &str) {
        let entity = Entity {
            kind: EntityKind::Buyer,
            label: self.name.chars().take(500).collect(),
            key: format!("buyer:{}", self.nit.unwrap_or(self.name)).chars().take(300).collect(),
            identifier: self.nit.map(nit::display),
            identifier_scheme: self.nit.map(|_| "NIT".into()),
        };
        draft.relation = Some(Relation::buyer(&entity, key, record));
        draft.entity = Some(entity);
        let place = self.department.and_then(|name| places::named(Level::Department, name, None));
        draft.geography = place
            .map(|place| Geography::department(place, "Departamento de la entidad que compra"));
    }
}

/// The day at the start of a published date.
pub fn day(text: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(text.get(..10)?, "%Y-%m-%d").ok()
}
