//! Builds an edition from the rows of its source, and puts it in use.
//!
//! A draft takes the rows as they arrive, page by page, and files each one under its square of the
//! grid. Finishing it writes them again in the order of the grid, proves that every source row is
//! accounted for, draws every tile once to learn its weight and seals the record. Only publishing
//! changes the list of editions, so anything that fails before leaves the one in use untouched.

use std::collections::{BTreeMap, BTreeSet, HashSet};

use serde::Deserialize;
use serde_json::{Map, Value, json};
use traza_kit::{At, Error, Result, digest, sha256};
use traza_net::{
    Lake, Select,
    lake::{self, Kind, Loader},
};

use crate::{
    drawing,
    grid::{self, Bounds},
    ground::Place,
    layers::Layer,
    manifest::{
        Acquisition, CityRecord, FeatureRecord, FieldRecord, Join, Manifest, Publication, Quality,
        SAMPLE, TileRecord, VERSION,
    },
    shape::{self, Flaw, Shape},
    store::{self, Features, Question, REGISTRY},
    values::{self, Outcome},
};

/// Editions kept for each layer.
const KEPT: usize = 2;
/// Rows written at a time.
const PAGE: usize = 2_000;

/// One feature as a map service publishes it.
#[derive(Debug, Clone, Deserialize)]
pub struct Published {
    #[serde(default)]
    pub id: Option<i64>,
    #[serde(default)]
    pub properties: Map<String, Value>,
    #[serde(default)]
    pub geometry: Value,
}

/// An edition while its source is being read.
pub struct Draft<'a> {
    lake: &'a Lake,
    layer: &'static Layer,
    at: At,
    rows: Loader,
    seen: HashSet<i64>,
    quality: Quality,
    bounds: Option<Bounds>,
    notes: Vec<String>,
}

/// Where a feature is: its place, and for areas its box, size and outline.
struct Located {
    place: Place,
    area: Option<(Bounds, f64, Shape)>,
}

impl<'a> Draft<'a> {
    pub fn begin(lake: &'a Lake, layer: &'static Layer, at: At) -> Result<Self> {
        let rows = loader(lake, layer, &format!("{}-raw", dataset(layer, at)), at)?;
        Ok(Self {
            lake,
            layer,
            at,
            rows,
            seen: HashSet::new(),
            quality: Quality::default(),
            bounds: None,
            notes: layer.notes.iter().map(|note| note.0.to_owned()).collect(),
        })
    }

    /// Says in the record that these rows are invented.
    pub fn as_sample(mut self) -> Self {
        self.notes.insert(0, SAMPLE.into());
        self
    }

    /// Source rows read so far.
    pub fn rows(&self) -> u64 {
        self.quality.source_rows
    }

    /// Adds one page of the source.
    pub fn add(&mut self, page: &[Published]) -> Result<()> {
        let mut rows = Vec::with_capacity(page.len());
        for feature in page {
            rows.extend(self.row(feature)?);
        }
        let receipt = digest(&rows);
        self.rows.append(&rows, &receipt)
    }

    fn row(&mut self, feature: &Published) -> Result<Option<Map<String, Value>>> {
        let id = feature.id.filter(|id| *id >= 0 && self.seen.insert(*id));
        let Some(id) = id else {
            return Err(Error::integrity(
                "GEO_SOURCE_ID_INVALID",
                "La fuente repitió o dejó sin identificar un registro.",
            ));
        };
        self.quality.source_rows += 1;
        let mut row = Map::new();
        for field in &self.layer.fields {
            let raw = feature.properties.get(&field.source).ok_or_else(|| {
                Error::integrity(
                    "GEO_SOURCE_SCHEMA_CHANGED",
                    "A la fuente le falta una columna que esta capa necesita.",
                )
                .with("column", field.source.clone())
            })?;
            match values::read(field, raw) {
                Outcome::Known(value) => {
                    row.insert(field.name.clone(), value);
                }
                Outcome::Missing => tally(&mut self.quality.values_missing, &field.name),
                Outcome::Refused => tally(&mut self.quality.values_out_of_range, &field.name),
            }
        }
        let Some(located) = self.locate(&feature.geometry) else { return Ok(None) };
        let bounds = located.area.as_ref().map(|(bounds, ..)| *bounds);
        let bounds = bounds.or_else(|| Bounds::of([located.place])).ok_or_else(unreachable_box)?;
        self.bounds = Some(self.bounds.map_or(bounds, |all| all.join(bounds)));
        self.quality.retained += 1;
        row.insert("fid".into(), id.into());
        row.insert("cell".into(), grid::cell(&bounds).into());
        row.insert("lon".into(), rounded(located.place[0], 9).into());
        row.insert("lat".into(), rounded(located.place[1], 9).into());
        if let Some((bounds, area, shape)) = located.area {
            let sides = ["west", "south", "east", "north"].into_iter().zip(bounds.to_array());
            row.extend(sides.map(|(name, side)| (name.to_owned(), side.into())));
            row.insert("area_m2".into(), rounded(area, 3).into());
            row.insert("shape".into(), shape.write().into());
        }
        Ok(Some(row))
    }

    /// Reads where a feature is, or counts why it cannot be placed.
    fn locate(&mut self, geometry: &Value) -> Option<Located> {
        let quality = &mut self.quality;
        let read = if self.layer.points {
            shape::point(geometry).map(|place| (Located { place, area: None }, false))
        } else {
            Shape::published(geometry).and_then(|(shape, repaired)| {
                let place = shape.interior().ok_or(Flaw::Collapsed)?;
                let bounds = shape.bounds().ok_or(Flaw::Collapsed)?;
                let area = shape.area();
                Ok((Located { place, area: Some((bounds, area, shape)) }, repaired))
            })
        };
        match read {
            Err(Flaw::Unreadable) => quality.unparseable_geometry += 1,
            Err(Flaw::WrongKind) => quality.wrong_geometry_type += 1,
            Err(Flaw::Collapsed) => quality.collapsed_geometry += 1,
            Ok((located, repaired)) => {
                if Bounds::from_array(self.layer.city.bounds).holds(located.place) {
                    quality.repaired_geometry += u64::from(repaired);
                    return Some(located);
                }
                quality.outside_city_bounds += 1;
            }
        }
        None
    }

    /// Leaves the edition ready to be used. `join` accompanies the layers whose figures come from
    /// a table apart from their limits.
    pub fn finish(self, acquisition: Acquisition, join: Option<Join>) -> Result<Ready<'a>> {
        if self.quality.source_rows != acquisition.count_after {
            self.rows.discard();
            return Err(Error::integrity(
                "GEO_ROWS_UNRECONCILED",
                "La fuente anunció otra cantidad de registros.",
            ));
        }
        let (lake, layer, at) = (self.lake, self.layer, self.at);
        let raw = lake.publish(self.rows)?;
        let name = dataset(layer, at);
        let sorted = sort(lake, layer, &raw.manifest.dataset, &name, at);
        lake.drop_table(&raw.manifest.dataset)?;
        let features = sorted?;
        match seal(&features, self.quality, self.bounds, self.notes, acquisition, join, at) {
            Ok((manifest, text)) => Ok(Ready { lake, layer, manifest, text, dataset: name }),
            Err(error) => {
                lake.drop_table(&name)?;
                Err(error)
            }
        }
    }

    /// Gives up. Nothing of this draft stays.
    pub fn discard(self) {
        self.rows.discard();
    }
}

/// A finished edition that is not in use yet.
pub struct Ready<'a> {
    lake: &'a Lake,
    layer: &'static Layer,
    pub manifest: Manifest,
    text: String,
    dataset: String,
}

impl Ready<'_> {
    /// Puts the edition in use.
    pub fn publish(self) -> Result<Manifest> {
        if let Err(error) = enlist(self.lake, self.layer, &self.manifest, &self.text, &self.dataset)
        {
            self.lake.drop_table(&self.dataset)?;
            return Err(error);
        }
        Ok(self.manifest)
    }
}

/// Removes what a stopped build of this layer may have left behind. Example tables stay. Only one
/// layer is built at a time, so every unfinished copy is an orphan.
pub fn sweep(lake: &Lake, layer: &Layer) -> Result<()> {
    lake.sweep("geo-")?;
    let mut listed = HashSet::new();
    if let Some(list) = lake.local(REGISTRY)? {
        list.walk(&Select::from(REGISTRY).columns(["dataset"]), |row| {
            listed.extend(row.text(0).map(str::to_owned));
            Ok(())
        })?;
    }
    let prefix = format!("geo-{}-", layer.id);
    for table in lake.downloaded()? {
        let name = &table.manifest.dataset;
        let moment = name.strip_prefix(&prefix).and_then(|rest| rest.get(..9));
        let ours = moment.is_some_and(|moment| {
            moment.ends_with('T') && moment[..8].bytes().all(|b| b.is_ascii_digit())
        });
        if ours && !table.manifest.sample && !listed.contains(name) {
            lake.drop_table(name)?;
        }
    }
    Ok(())
}

fn unreachable_box() -> Error {
    Error::internal("a located feature always has a box")
}

fn tally(counts: &mut BTreeMap<String, u64>, name: &str) {
    *counts.entry(name.to_owned()).or_default() += 1;
}

fn rounded(value: f64, places: i32) -> f64 {
    let scale = 10_f64.powi(places);
    (value * scale).round() / scale
}

fn dataset(layer: &Layer, at: At) -> String {
    format!("geo-{}-{}", layer.id, at.format("%Y%m%dT%H%M%SZ"))
}

fn loader(lake: &Lake, layer: &Layer, name: &str, at: At) -> Result<Loader> {
    lake.loader(lake::Manifest {
        dataset: name.into(),
        name: layer.title.clone(),
        generation: at.format("%Y%m%dT%H%M%SZ").to_string(),
        started_at: at,
        finished_at: None,
        source_updated_at: None,
        columns: store::columns(layer),
        excluded: Vec::new(),
        rows: 0,
        expected: None,
        sha256: String::new(),
        sample: false,
    })
}

/// Writes the rows again in the order of the grid, so that neighbours are read together.
fn sort(lake: &Lake, layer: &'static Layer, from: &str, to: &str, at: At) -> Result<Features> {
    let raw = lake.local(from)?.ok_or_else(|| Error::internal("draft table missing"))?;
    let columns = store::columns(layer);
    let mut out = loader(lake, layer, to, at)?;
    let mut page: Vec<Map<String, Value>> = Vec::with_capacity(PAGE);
    let select =
        Select::from(from).columns(columns.iter().map(|(name, _)| name)).asc("cell").asc("fid");
    let copied = raw.walk(&select, |row| {
        let value = |index: usize, kind: Kind| match kind {
            Kind::Number => {
                row.integer(index).map(Value::from).or_else(|| row.number(index).map(Value::from))
            }
            _ => row.text(index).map(Value::from),
        };
        let cells = columns.iter().enumerate();
        page.push(
            cells
                .filter_map(|(index, (name, kind))| Some((name.clone(), value(index, *kind)?)))
                .collect(),
        );
        if page.len() == PAGE {
            out.append(&page, &digest(&page))?;
            page.clear();
        }
        Ok(())
    });
    let written = copied.and_then(|()| {
        if !page.is_empty() {
            out.append(&page, &digest(&page))?;
        }
        out.index(["cell"])
    });
    if let Err(error) = written {
        out.discard();
        return Err(error);
    }
    Ok(Features { layer, table: lake.publish(out)? })
}

/// Draws the whole layer once and seals its record.
fn seal(
    features: &Features,
    quality: Quality,
    bounds: Option<Bounds>,
    method_notes: Vec<String>,
    acquisition: Acquisition,
    join: Option<Join>,
    at: At,
) -> Result<(Manifest, String)> {
    let layer = features.layer;
    let (content, rows) = features.digest()?;
    let size: u64 = std::fs::metadata(features.table.path())?.len();
    let source: Publication = serde_json::from_value(layer.described_source())?;
    Manifest {
        schema_version: VERSION.into(),
        layer_id: layer.id.clone(),
        revision_id: format!("{}-{}", at.format("%Y%m%dT%H%M%SZ"), &content[..12]),
        spec_sha256: layer.digest(),
        city: CityRecord::from(layer.city),
        theme: layer.theme,
        analytics: layer.reading,
        title: layer.title.clone(),
        description: layer.description.clone(),
        geometry_kind: layer.geometry().into(),
        source,
        fields: layer.fields.iter().map(FieldRecord::from).collect(),
        acquisition,
        table_join: join,
        features: FeatureRecord {
            row_count: rows,
            bounds: bounds.map(Bounds::to_array),
            bytes: size,
            sha256: content,
        },
        tiles: weigh(features)?,
        quality,
        method_notes,
        built_at: at,
        sha256: String::new(),
    }
    .seal()
}

fn weigh(features: &Features) -> Result<TileRecord> {
    let layer = features.layer;
    let mut touched = BTreeSet::new();
    let sides = if layer.points {
        ["lon", "lat", "lon", "lat"]
    } else {
        ["west", "south", "east", "north"]
    };
    features.visit(&Question { fields: &sides, ..Question::default() }, |found| {
        let sides = [0, 1, 2, 3].map(|side| found.number(side).unwrap_or_default());
        for z in layer.zooms {
            let squares = drawing::squares(layer, &Bounds::from_array(sides), *z);
            touched.extend(squares.map(|(x, y)| (*z, x, y)));
        }
        Ok(())
    })?;
    let mut record = TileRecord {
        layer_name: layer.tile_layer.into(),
        min_zoom: layer.min_zoom(),
        max_zoom: layer.max_zoom(),
        properties: layer.drawn().map(|field| field.name.clone()).collect(),
        tile_count: 0,
        feature_instances: 0,
        max_tile_bytes: 0,
        bytes: 0,
        sha256: sha256(""),
    };
    for (z, x, y) in touched {
        let Some(tile) = drawing::draw(features, z, x, y)? else { continue };
        record.tile_count += 1;
        record.feature_instances += tile.features as u64;
        record.max_tile_bytes = record.max_tile_bytes.max(tile.size as u64);
        record.bytes += tile.packed.len() as u64;
        record.sha256 = sha256(format!("{}{z}/{x}/{y}{}", record.sha256, sha256(&tile.packed)));
    }
    Ok(record)
}

/// Puts an edition in use and lets go of the ones that are no longer kept.
fn enlist(
    lake: &Lake,
    layer: &Layer,
    manifest: &Manifest,
    text: &str,
    dataset: &str,
) -> Result<()> {
    let entry = |id: &str, revision: &str, dataset: &str, current: bool, text: &str| {
        json!({
            "layer_id": id,
            "revision_id": revision,
            "dataset": dataset,
            "current": current,
            "manifest": text,
        })
    };
    let mut rows = vec![entry(&layer.id, &manifest.revision_id, dataset, true, text)];
    let mut dropped = Vec::new();
    // Example layers are never listed beside real ones.
    if let Some(list) = lake.local(REGISTRY)?.filter(|list| !list.manifest.sample) {
        let mut kept = 1;
        let select = Select::from(REGISTRY)
            .columns(["layer_id", "revision_id", "dataset", "current", "manifest"])
            .asc("rowid");
        list.walk(&select, |row| {
            let [id, revision, dataset, current, text] =
                [0, 1, 2, 3, 4].map(|index| row.text(index).unwrap_or_default());
            let same = id == layer.id;
            if same && kept == KEPT {
                dropped.push(dataset.to_owned());
                return Ok(());
            }
            kept += usize::from(same);
            rows.push(entry(id, revision, dataset, !same && current == "true", text));
            Ok(())
        })?;
    }
    let rows: Vec<Map<String, Value>> =
        rows.into_iter().filter_map(|row| row.as_object().cloned()).collect();
    let now = At::now();
    let columns = [
        ("layer_id", Kind::Text),
        ("revision_id", Kind::Text),
        ("dataset", Kind::Text),
        ("current", Kind::Flag),
        ("manifest", Kind::Text),
    ];
    let mut list = lake.loader(lake::Manifest {
        dataset: REGISTRY.into(),
        name: "Ediciones de las capas de ciudad".into(),
        generation: now.format("%Y%m%dT%H%M%S%6fZ").to_string(),
        started_at: now,
        finished_at: None,
        source_updated_at: None,
        columns: columns.map(|(name, kind)| (name.to_owned(), kind)).into(),
        excluded: Vec::new(),
        rows: 0,
        expected: Some(rows.len() as u64),
        sha256: String::new(),
        sample: false,
    })?;
    list.append(&rows, &digest(&rows))?;
    lake.publish(list)?;
    dropped.iter().try_for_each(|dataset| lake.drop_table(dataset))
}
