//! Where the layers live.
//!
//! Every build of a layer is an *edition*: one downloaded table of the lake, named
//! `geo-<layer>-<moment>`, with a row per feature. The table `geo-layers` lists the editions, holds
//! the sealed record of each one and says which is in use. Publishing writes a new table and then
//! a new list, so a reader sees either the old edition or the new one, never a mixture. The
//! previous edition is kept, because saved analyses name the one they used.
//!
//! Columns of an edition, besides those the layer defines:
//!
//! - `fid`: the identity of the feature at the source.
//! - `cell`: the square of [`crate::grid`] it is filed under. It is the only index, and rows are
//!   written in its order, so an area is read from neighbouring pages of the file.
//! - `lon`, `lat`: a place surely inside it. A selection takes the features whose place falls in.
//! - `west`, `south`, `east`, `north`: its box. Areas only.
//! - `area_m2`: square metres in EPSG:9377. Areas only.
//! - `shape`: its outline as [`crate::shape`] writes it. Areas only, and always the last column.

use std::{collections::HashMap, fmt::Write as _, sync::Arc};

use parking_lot::Mutex;
use sha2::{Digest as _, Sha256};
use traza_kit::{Error, Result};
use traza_net::{
    Expr, Lake, Select,
    lake::{Kind, LocalTable, Visited},
};

use crate::{
    grid::Bounds,
    ground::Place,
    layers::{self, Layer, Stored},
    manifest::{Manifest, damaged},
    shape::Shape,
};

/// The list of editions.
pub const REGISTRY: &str = "geo-layers";

/// The rows of one edition.
#[derive(Clone)]
pub struct Features {
    pub layer: &'static Layer,
    pub table: Arc<LocalTable>,
}

/// What to read from an edition.
#[derive(Default)]
pub struct Question<'a> {
    /// Only features whose box may touch this one.
    pub within: Option<Bounds>,
    /// Columns to read, by name.
    pub fields: &'a [&'a str],
    pub keep: Vec<Expr>,
    /// Whether the outline is needed too.
    pub outlines: bool,
}

/// One feature while an edition is being read.
pub struct Found<'a> {
    row: &'a Visited<'a>,
    first_field: usize,
    outline: Option<usize>,
}

impl Features {
    pub fn dataset(&self) -> &str {
        &self.table.manifest.dataset
    }

    /// Reads the matching features one by one.
    pub fn visit(
        &self,
        question: &Question<'_>,
        mut each: impl FnMut(&Found<'_>) -> Result<()>,
    ) -> Result<()> {
        let mut columns = vec!["fid", "lon", "lat"];
        if !self.layer.points {
            columns.push("area_m2");
        }
        let first_field = columns.len();
        columns.extend(question.fields);
        let outline = (question.outlines && !self.layer.points).then_some(columns.len());
        if outline.is_some() {
            columns.push("shape");
        }
        let mut select = Select::from(self.dataset()).columns(columns);
        if let Some(bounds) = &question.within {
            select = select.filter(bounds.touching(self.layer.points));
        }
        for condition in &question.keep {
            select = select.filter(condition.clone());
        }
        self.table.walk(&select, |row| each(&Found { row, first_field, outline }))
    }

    /// Digest of every value of every row, in the order they are stored, and how many there are.
    pub fn digest(&self) -> Result<(String, u64)> {
        let columns = columns(self.layer);
        let select =
            Select::from(self.dataset()).columns(columns.iter().map(|(name, _)| name)).asc("rowid");
        let (mut digest, mut rows, mut line) = (Sha256::new(), 0, String::new());
        self.table.walk(&select, |row| {
            line.clear();
            for index in 0..columns.len() {
                let written = if let Some(text) = row.text(index) {
                    line.push_str(text);
                    Ok(())
                } else if let Some(whole) = row.integer(index) {
                    write!(line, "{whole}")
                } else if let Some(number) = row.number(index) {
                    write!(line, "{number}")
                } else {
                    // A missing value is not the same as an empty text.
                    line.push('\u{0}');
                    Ok(())
                };
                written.map_err(Error::internal)?;
                line.push('\u{1f}');
            }
            line.push('\n');
            digest.update(&line);
            rows += 1;
            Ok(())
        })?;
        Ok((hex::encode(digest.finalize()), rows))
    }
}

/// Every column of an edition of this layer, in order.
pub fn columns(layer: &Layer) -> Vec<(String, Kind)> {
    let number = |name: &str| (name.to_owned(), Kind::Number);
    let mut columns: Vec<_> = ["fid", "cell", "lon", "lat"].map(number).into();
    if !layer.points {
        columns.extend(["west", "south", "east", "north", "area_m2"].map(number));
    }
    columns.extend(layer.fields.iter().map(|field| {
        let kind = match field.stored {
            Stored::Text => Kind::Text,
            Stored::Date => Kind::Date,
            _ => Kind::Number,
        };
        (field.name.clone(), kind)
    }));
    if !layer.points {
        columns.push(("shape".into(), Kind::Text));
    }
    columns
}

impl Found<'_> {
    pub fn id(&self) -> i64 {
        self.row.integer(0).unwrap_or_default()
    }
    /// The place that decides whether a selection takes the feature.
    pub fn place(&self) -> Place {
        [1, 2].map(|index| self.row.number(index).unwrap_or_default())
    }
    /// Square metres, for areas.
    pub fn area(&self) -> f64 {
        self.row.number(3).unwrap_or_default()
    }
    pub fn text(&self, field: usize) -> Option<&str> {
        self.row.text(self.first_field + field)
    }
    pub fn number(&self, field: usize) -> Option<f64> {
        self.row.number(self.first_field + field)
    }
    pub fn whole(&self, field: usize) -> Option<i64> {
        self.row.integer(self.first_field + field)
    }
    pub fn outline(&self) -> Result<Shape> {
        let text = self.outline.and_then(|index| self.row.text(index));
        text.and_then(Shape::read).ok_or_else(damaged)
    }
}

/// One published build of a layer.
pub struct Edition {
    pub layer: &'static Layer,
    pub manifest: Manifest,
    /// The sealed record exactly as it was stored.
    pub text: String,
    /// The one in use. The others are kept for the analyses that name them.
    pub current: bool,
    /// Example data that must never be mistaken for a real reading.
    pub sample: bool,
    dataset: String,
    features: Option<Features>,
    /// Whether the content matched its digest the last time it was compared.
    sound: Mutex<Option<bool>>,
}

impl Edition {
    pub fn revision(&self) -> &str {
        &self.manifest.revision_id
    }

    /// The rows, once it is proven that they are the ones that were published.
    pub fn features(&self) -> Result<&Features> {
        let mut sound = self.sound.lock();
        let sound = *sound.get_or_insert_with(|| self.is_sound());
        self.features.as_ref().filter(|_| sound).ok_or_else(damaged)
    }

    /// Compares the content with its digest again. The file may have been damaged since.
    pub fn prove(&self) {
        let sound = self.is_sound();
        *self.sound.lock() = Some(sound);
    }

    fn is_sound(&self) -> bool {
        let record = &self.manifest.features;
        let sound = self.features.as_ref().is_some_and(|features| {
            features
                .digest()
                .is_ok_and(|(digest, rows)| digest == record.sha256 && rows == record.row_count)
        });
        if !sound {
            tracing::error!(layer = self.layer.id, dataset = self.dataset, "layer damaged");
        }
        sound
    }
}

/// What this installation has.
#[derive(Default)]
pub struct Shelved {
    pub editions: Vec<Arc<Edition>>,
    /// Layers in use whose record cannot be read.
    pub unreadable: Vec<&'static Layer>,
}

impl Shelved {
    /// The edition in use, or the one with this revision.
    pub fn edition(&self, layer: &Layer, revision: Option<&str>) -> Option<&Arc<Edition>> {
        self.editions.iter().find(|edition| {
            edition.layer.id == layer.id
                && revision.map_or(edition.current, |revision| edition.revision() == revision)
        })
    }
}

/// The editions, read again only when the list changes.
#[derive(Default)]
pub struct Shelf(Mutex<Option<(Arc<LocalTable>, Arc<Shelved>)>>);

impl Shelf {
    pub fn read(&self, lake: &Lake) -> Result<Arc<Shelved>> {
        let Some(list) = lake.local(REGISTRY)? else { return Ok(Arc::default()) };
        let mut held = self.0.lock();
        if let Some((from, shelved)) = &*held
            && Arc::ptr_eq(from, &list)
        {
            return Ok(shelved.clone());
        }
        let before = held.take().map(|(_, shelved)| shelved).unwrap_or_default();
        let mut shelved = read_list(lake, &list)?;
        let known: HashMap<&str, &Arc<Edition>> =
            before.editions.iter().map(|edition| (edition.text.as_str(), edition)).collect();
        // What was already proven does not need to be proven again.
        for edition in &mut shelved.editions {
            if let Some(same) = known.get(edition.text.as_str())
                && same.current == edition.current
                && same.is_same_table(edition)
            {
                *edition = Arc::clone(same);
            }
        }
        let shelved = Arc::new(shelved);
        *held = Some((list, shelved.clone()));
        Ok(shelved)
    }
}

impl Edition {
    fn is_same_table(&self, other: &Self) -> bool {
        match (&self.features, &other.features) {
            (Some(mine), Some(theirs)) => Arc::ptr_eq(&mine.table, &theirs.table),
            _ => false,
        }
    }
}

fn read_list(lake: &Lake, list: &LocalTable) -> Result<Shelved> {
    let mut shelved = Shelved::default();
    let select =
        Select::from(REGISTRY).columns(["layer_id", "dataset", "current", "manifest"]).asc("rowid");
    list.walk(&select, |row| {
        let [id, dataset, current, text] =
            [0, 1, 2, 3].map(|index| row.text(index).unwrap_or_default());
        // A layer that is no longer defined has nothing to show.
        let Some(layer) = layers::find(id) else { return Ok(()) };
        let current = current == "true";
        match Manifest::open(text) {
            Ok(manifest) => shelved.editions.push(Arc::new(Edition {
                layer,
                manifest,
                text: text.into(),
                current,
                sample: list.manifest.sample,
                // Without its table the edition is still listed, so people learn it is damaged.
                features: lake.local(dataset).ok().flatten().map(|table| Features { layer, table }),
                dataset: dataset.into(),
                sound: Mutex::default(),
            })),
            Err(_) if current => shelved.unreadable.push(layer),
            Err(_) => {}
        }
        Ok(())
    })?;
    Ok(shelved)
}
