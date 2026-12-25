//! A reading of the map that a person decided to keep: one place, or two compared.
//!
//! A brief holds the exact figures and the sealed record of every edition behind them, so it can
//! be read years later without the layers. A person sees it before saving it, and saving repeats
//! the whole reading. If anything differs from what they saw, nothing is saved.

use std::collections::BTreeMap;

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use traza_cases::{
    Cases, request_hash,
    work::{Content, CreateWork, Evidence, EvidenceKind, Kind, Revision},
};
use traza_db::{Key, Tx};
use traza_kit::{
    At, Check, Digest, Error, Identifier, List, Result, Rule, Str, Text, canon, choice, rule,
    sha256,
};
use traza_web::Caller;

use crate::{
    manifest::Manifest,
    selection::{Circle, Selection},
    service::{Geo, Wanted, in_service, known},
};

type Checked = std::result::Result<(), Rule>;

pub const VERSION: &str = "city-brief/1";
/// Name of the source under which a case keeps a brief.
pub const SOURCE: &str = "geo:city-brief/1";

/// Most bytes of a record, of a reading and of the whole brief.
const RECORD: usize = 65_536;
const READING: usize = 262_144;
const WHOLE: usize = 786_432;

/// What nobody should conclude from a brief. They travel with it.
const LIMITS: [&str; 5] = [
    "Resultado retenido de las selecciones explícitas; no es una estimación de demanda ni \
     recomendación de inversión.",
    "El círculo y sus filtros no cambian el periodo, universo o método de la fuente.",
    "Los valores ausentes no son cero. Las áreas pueden solaparse; sus totales no deben sumarse \
     como territorios independientes.",
    "Las proyecciones de UPZ y los censos suman unidades completas por punto interior; no estiman \
     personas dentro del círculo.",
    "Las revisiones relacionadas se fijan individualmente; no se afirma una captura atómica de \
     distintas fuentes.",
];

choice! {
    /// What a brief is about.
    pub enum About {
        City = "city" => "Ciudad",
    }
}

fn city() -> About {
    About::City
}

/// A circle with the exact digits a person chose.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Spot {
    pub lon: Decimal,
    pub lat: Decimal,
    pub radius_m: Decimal,
}

impl Spot {
    pub fn circle(&self) -> Circle {
        // The digits as text give the nearest binary number, which a division would not.
        let near = |exact: Decimal| exact.to_string().parse().unwrap_or(f64::NAN);
        Circle { lon: near(self.lon), lat: near(self.lat), radius_m: near(self.radius_m) }
    }
}

/// One place to read, with the exact editions to read it from.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Chosen {
    pub label: Str<1, 120>,
    pub layer_id: String,
    pub revision_id: String,
    /// Null for the whole layer. It has to be said, never left out.
    #[serde(deserialize_with = "Option::deserialize")]
    pub circle: Option<Spot>,
    #[serde(default)]
    pub filters: BTreeMap<String, List<Str<1, 80>, 64>>,
    /// Hazard editions the census is compared with, by layer.
    #[serde(default)]
    pub related_revisions: BTreeMap<String, String>,
}

impl Chosen {
    fn wanted(&self) -> Wanted {
        let texts = |values: &[Str<1, 80>]| values.iter().map(ToString::to_string).collect();
        Wanted {
            circle: self.circle.map(|spot| spot.circle()),
            filters: self.filters.iter().map(|(name, v)| (name.clone(), texts(v))).collect(),
            revision: Some(self.revision_id.clone()),
            related: Some(self.related_revisions.clone()),
        }
    }

    /// Whether both read the same thing, whatever they are called.
    fn same_as(&self, other: &Self) -> bool {
        let named = Self { label: self.label.clone(), ..other.clone() };
        *self == named
    }
}

/// Whether a text can be the identity of a layer.
pub fn is_layer(id: &str) -> bool {
    (3..=64).contains(&id.len())
        && id.starts_with(|c: char| c.is_ascii_lowercase())
        && id.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// Whether a text can be the identity of an edition, such as `20261201T060100Z-0a1b2c3d4e5f`.
pub fn is_revision(id: &str) -> bool {
    let digits = |part: &str| part.bytes().all(|b| b.is_ascii_digit());
    let sealed = |part: &str| part.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    id.is_ascii()
        && id.len() == 29
        && digits(&id[..8])
        && &id[8..9] == "T"
        && digits(&id[9..15])
        && &id[15..17] == "Z-"
        && sealed(&id[17..])
}

impl Check for Chosen {
    fn check(&self) -> Checked {
        let field = "REQUEST_VALIDATION_FAILED";
        rule!(is_layer(&self.layer_id), field, "layer_id");
        rule!(is_revision(&self.revision_id), field, "revision_id");
        if let Some(spot) = &self.circle {
            let within = |value: Decimal, low: i64, high: i64| {
                (Decimal::from(low)..=Decimal::from(high)).contains(&value)
            };
            let valid = within(spot.lon, -180, 180)
                && within(spot.lat, -85, 85)
                && within(spot.radius_m, 10, 50_000);
            rule!(valid, "GEO_CIRCLE_INVALID", "circle");
        }
        let named = |name: &String| (1..=63).contains(&name.chars().count());
        let filters = self.filters.len() <= 10
            && self.filters.iter().all(|(name, values)| named(name) && !values.is_empty());
        rule!(filters, "GEO_BRIEF_FILTERS_INVALID", "filters");
        let related = self.related_revisions.len() <= 4
            && self.related_revisions.iter().all(|(id, rev)| is_layer(id) && is_revision(rev));
        rule!(related, field, "related_revisions");
        Ok(())
    }
}

/// What a person asks a brief to answer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    #[serde(default = "city")]
    pub kind: About,
    pub title: Str<1, 200>,
    pub question: Text,
    pub selections: List<Chosen, 2>,
}

impl Check for Request {
    fn check(&self) -> Checked {
        rule!(!self.selections.is_empty(), "GEO_BRIEF_SELECTION_REQUIRED", "selections");
        for chosen in &self.selections {
            chosen.check()?;
        }
        if let [first, second] = &self.selections[..] {
            let distinct = first.label != second.label && !first.same_as(second);
            rule!(distinct, "GEO_BRIEF_DISTINCT_SELECTIONS_REQUIRED", "selections");
        }
        Ok(())
    }
}

/// One place as it was read. The records are kept as the exact text that was sealed, so no other
/// program can change their digests by writing a number in another way.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub selector: Chosen,
    pub manifest_json: String,
    pub selection_json: String,
    pub selection_sha256: String,
    #[serde(default)]
    pub related_manifest_json: Vec<String>,
}

/// The parts of a snapshot, read and proven.
pub struct Opened {
    pub manifest: Manifest,
    pub selection: Selection,
    pub related: Vec<Manifest>,
}

impl Snapshot {
    /// Reads the records again and proves that they belong together.
    pub fn open(&self) -> Result<Opened> {
        let opened = Opened {
            manifest: Manifest::open(&self.manifest_json)?,
            selection: serde_json::from_str(&self.selection_json).map_err(|_| altered())?,
            related: self
                .related_manifest_json
                .iter()
                .map(|text| Manifest::open(text))
                .collect::<Result<_>>()?,
        };
        let (chosen, selection) = (&self.selector, &opened.selection);
        let named = |manifest: &Manifest| (manifest.layer_id.clone(), manifest.revision_id.clone());
        let related: BTreeMap<_, _> = opened.related.iter().map(named).collect();
        let bound = named(&opened.manifest)
            == (chosen.layer_id.clone(), chosen.revision_id.clone())
            && named(&opened.manifest)
                == (selection.layer_id.clone(), selection.revision_id.clone())
            && selection.circle == chosen.circle.map(|spot| spot.circle())
            && selection.related_revisions == chosen.related_revisions
            && related == chosen.related_revisions
            && related.len() == opened.related.len()
            && sha256(&self.selection_json) == self.selection_sha256;
        if bound { Ok(opened) } else { Err(altered()) }
    }
}

choice! {
    /// Whether two figures can be subtracted.
    pub enum Standing {
        Comparable = "comparable" => "Se pueden comparar",
        Missing = "missing_value" => "Falta uno de los datos",
        NoUnit = "unit_unavailable" => "La fuente no dice la unidad",
    }
}

/// One figure of both places. Figures are exact text, so subtracting them loses nothing.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Row {
    pub name: String,
    pub label: String,
    pub unit: Option<String>,
    pub left: Option<String>,
    pub right: Option<String>,
    pub difference: Option<String>,
    pub status: Standing,
}

/// A brief as a person sees it before saving it, and as a case keeps it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Preview {
    pub schema_version: String,
    pub tenant_id: String,
    pub principal_id: String,
    pub request: Request,
    pub snapshots: Vec<Snapshot>,
    pub comparison: Vec<Row>,
    pub limitations: Vec<String>,
    pub sha256: String,
}

impl Preview {
    /// Reads a saved brief and proves that nothing in it changed.
    pub fn open(payload: &Map<String, Value>) -> Result<Self> {
        let value = Value::Object(payload.clone());
        let (_, sha256) = canon::seal(value.clone(), "sha256");
        let preview: Self = serde_json::from_value(value).map_err(|_| altered())?;
        let chosen = preview.snapshots.iter().map(|snapshot| &snapshot.selector);
        let same = preview.schema_version == VERSION
            && preview.sha256 == sha256
            && chosen.eq(preview.request.selections.iter());
        if same { Ok(preview) } else { Err(altered()) }
    }

    fn seal(mut self) -> Result<Self> {
        let value = serde_json::to_value(&self)?;
        let (value, sha256) = canon::seal(value, "sha256");
        if value.to_string().len() > WHOLE {
            return Err(unsuitable());
        }
        self.sha256 = sha256;
        Ok(self)
    }
}

/// A command that saves a brief as a new case.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Save {
    #[serde(default = "market")]
    pub kind: Kind,
    pub title: Str<1, 200>,
    pub content: Content,
    #[serde(default)]
    pub opportunity_case_id: Option<Identifier>,
    #[serde(default)]
    pub candidate_ids: List<Identifier, 10>,
    #[serde(default)]
    pub market_query: Str<0, 120>,
    #[serde(default)]
    pub market_family: Str<0, 80>,
    pub city_brief: Request,
    /// Digest of the preview the person saw.
    pub preview_sha256: Digest,
}

fn market() -> Kind {
    Kind::Market
}

impl Save {
    pub fn new(content: Content, city_brief: Request, preview_sha256: Digest) -> Self {
        Self {
            kind: Kind::Market,
            title: city_brief.title.clone(),
            content,
            opportunity_case_id: None,
            candidate_ids: List::default(),
            market_query: Str::default(),
            market_family: Str::default(),
            city_brief,
            preview_sha256,
        }
    }

    fn case(&self) -> CreateWork {
        CreateWork {
            kind: self.kind,
            title: self.title.clone(),
            content: self.content.clone(),
            opportunity_case_id: self.opportunity_case_id.clone(),
            candidate_ids: self.candidate_ids.clone(),
            market_query: self.market_query.clone(),
            market_family: self.market_family.clone(),
        }
    }
}

impl Check for Save {
    fn check(&self) -> Checked {
        rule!(self.kind == Kind::Market, "REQUEST_VALIDATION_FAILED", "kind");
        self.case().check()?;
        self.city_brief.check()?;
        let same = self.title == self.city_brief.title
            && self.content.scope.question == self.city_brief.question
            && self.market_query.is_empty()
            && self.market_family.is_empty();
        rule!(same, "GEO_BRIEF_WORK_SCOPE_MISMATCH");
        Ok(())
    }
}

fn altered() -> Error {
    Error::integrity(
        "GEO_BRIEF_INTEGRITY_INVALID",
        "Este análisis guardado no pasó la verificación.",
    )
}

fn unsuitable() -> Error {
    Error::invalid("GEO_BRIEF_INVALID", "Con esa lectura no se puede armar un análisis.")
}

fn incompatible() -> Error {
    Error::invalid(
        "GEO_BRIEF_COMPARISON_INCOMPATIBLE",
        "Para comparar dos lugares usa la misma capa, el mismo radio y los mismos filtros.",
    )
}

/// Reads every place of the request and seals the answer, without saving anything.
pub async fn preview(caller: &Caller, request: &Request) -> Result<Preview> {
    let (tenant, person) = caller.read(|tx| {
        allowed(caller, tx, request)?;
        Ok((tx.tenant()?.to_owned(), tx.principal_id()?.to_owned()))
    })?;
    let mut snapshots = Vec::new();
    for chosen in &request.selections {
        snapshots.push(keep(caller, chosen).await?);
    }
    let opened: Vec<Opened> = snapshots.iter().map(Snapshot::open).collect::<Result<_>>()?;
    let preview = Preview {
        schema_version: VERSION.into(),
        tenant_id: tenant,
        principal_id: person,
        request: request.clone(),
        snapshots,
        comparison: match &opened[..] {
            [first, second] => compare(first, second)?,
            _ => Vec::new(),
        },
        limitations: LIMITS.map(str::to_owned).into(),
        sha256: String::new(),
    }
    .seal()?;
    // Somebody may have paused a layer or changed a role while the files were being read.
    caller.read(|tx| allowed(caller, tx, request))?;
    Ok(preview)
}

/// Saves the brief as a new case, if it is still the one the person saw.
pub async fn save(caller: &Caller, key: &Key, body: &Save) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    let request = request_hash("create", body);
    // A command that was already saved answers the same, even if its layers are gone by now.
    let done = caller.read(|tx| {
        tx.require("case:create")?;
        cases.operation(tx, key, &request)
    })?;
    if let Some(done) = done {
        return Ok(done);
    }
    let preview = preview(caller, &body.city_brief).await?;
    if preview.sha256 != *body.preview_sha256 {
        return Err(Error::conflict(
            "GEO_BRIEF_PREVIEW_CHANGED",
            "Los datos cambiaron desde que los revisaste. Revísalos de nuevo antes de guardar.",
        ));
    }
    let found = Evidence::with_id(
        &format!("geo-brief-{}", preview.sha256),
        EvidenceKind::Market,
        SOURCE,
        &preview.sha256,
        &preview,
        true,
        At::now(),
    )?;
    caller.write(|tx| {
        if let Some(done) = cases.operation(tx, key, &request)? {
            return Ok(done);
        }
        allowed(caller, tx, &body.city_brief)?;
        cases.create_for(tx, &body.case(), vec![found], key, &request)
    })
}

/// Whether this person may use every layer of the request now. Nothing else can change the state
/// of a layer while a write is open, so the last check before saving is final.
fn allowed(caller: &Caller, tx: &Tx, request: &Request) -> Result<()> {
    tx.require("case:create")?;
    tx.require("geography:read")?;
    for chosen in &request.selections {
        for id in std::iter::once(&chosen.layer_id).chain(chosen.related_revisions.keys()) {
            in_service(caller, known(id)?)?;
        }
    }
    Ok(())
}

async fn keep(caller: &Caller, chosen: &Chosen) -> Result<Snapshot> {
    let geo = caller.get::<Geo>();
    let layer = known(&chosen.layer_id)?;
    let wanted = chosen.wanted();
    let selection = geo.select(caller, layer, &wanted).await?;
    let edition = geo.edition(caller, layer, Some(&chosen.revision_id))?;
    let related: Vec<String> = chosen
        .related_revisions
        .iter()
        .map(|(id, revision)| Ok(geo.edition(caller, known(id)?, Some(revision))?.text.clone()))
        .collect::<Result<_>>()?;
    let reading = traza_kit::canonical(&*selection);
    let mut names: Vec<&str> = selection.totals.iter().map(|total| total.name.as_str()).collect();
    names.sort_unstable();
    let ambiguous = names.windows(2).any(|pair| pair[0] == pair[1]);
    let heavy = reading.len() > READING
        || edition.text.len() > RECORD
        || related.iter().any(|text| text.len() > RECORD);
    if ambiguous || heavy {
        return Err(unsuitable());
    }
    Ok(Snapshot {
        selector: chosen.clone(),
        manifest_json: edition.text.clone(),
        selection_sha256: sha256(&reading),
        selection_json: reading,
        related_manifest_json: related,
    })
}

/// Subtracts the figures of the first place from those of the second. Both have to come from the
/// same edition and be read in the same way, or the difference would mean nothing.
fn compare(first: &Opened, second: &Opened) -> Result<Vec<Row>> {
    if first.manifest.sha256 != second.manifest.sha256 {
        return Err(incompatible());
    }
    rows(&first.selection, &second.selection)
}

/// The figures of two readings side by side.
pub fn rows(left: &Selection, right: &Selection) -> Result<Vec<Row>> {
    let radius = |selection: &Selection| selection.circle.map(|circle| circle.radius_m);
    let units = |selection: &Selection| {
        let totals = selection.totals.iter();
        totals.map(|total| (total.name.clone(), total.unit.clone())).collect::<Vec<_>>()
    };
    let alike = left.layer_id == right.layer_id
        && left.revision_id == right.revision_id
        && left.filters == right.filters
        && left.related_revisions == right.related_revisions
        && radius(left) == radius(right)
        && left.method == right.method
        && units(left) == units(right);
    if !alike {
        return Err(incompatible());
    }
    let mut rows = vec![row(
        ("record_count", "Registros de la capa", Some("registros")),
        Some(left.count.to_string()),
        Some(right.count.to_string()),
    )];
    let exact = |value: Option<f64>| value.map(|value| Value::from(value).to_string());
    rows.extend(
        left.totals.iter().zip(&right.totals).map(|(a, b)| {
            row((&a.name, &a.label, a.unit.as_deref()), exact(a.value), exact(b.value))
        }),
    );
    Ok(rows)
}

fn row(
    (name, label, unit): (&str, &str, Option<&str>),
    left: Option<String>,
    right: Option<String>,
) -> Row {
    let status = if left.is_none() || right.is_none() {
        Standing::Missing
    } else if unit.is_none() {
        Standing::NoUnit
    } else {
        Standing::Comparable
    };
    let difference = (status == Standing::Comparable)
        .then(|| Some((exact(right.as_deref()?)? - exact(left.as_deref()?)?).to_string()))
        .flatten();
    Row {
        name: name.into(),
        label: label.into(),
        unit: unit.map(str::to_owned),
        left,
        right,
        difference,
        status,
    }
}

/// A figure written as text, with or without an exponent.
pub fn exact(text: &str) -> Option<Decimal> {
    text.parse().or_else(|_| Decimal::from_scientific(text)).ok()
}
