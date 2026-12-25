//! How kept statistics look inside a case, also those the old application kept.

pub mod departments;
pub mod figures;
pub mod places;
pub mod scenarios;

use serde::de::DeserializeOwned;
use serde_json::Value;
use traza_cases::work::Evidence;
use traza_web::Html;

use crate::brief::{
    care::{self, CareBrief},
    department::{self, DepartmentBrief},
    digital::{self, DigitalBrief},
    places::{self as compared, PlacesBrief},
    published::{self, PublishedBrief},
};
use crate::scenario;

/// Draws a piece of evidence of this section. `None` when it belongs to another one.
pub fn draw(evidence: &Evidence) -> Option<Html> {
    let word = |name: &str| evidence.payload.get(name).and_then(Value::as_str);
    match word("schema_version").or_else(|| word("version"))? {
        compared::SCHEMA => Some(places::draw(&open::<PlacesBrief>(evidence)?)),
        department::SCHEMA => Some(departments::draw(&open::<DepartmentBrief>(evidence)?)),
        published::SCHEMA => {
            let brief: PublishedBrief = open(evidence)?;
            let cells = brief.snapshot.cells.iter().map(|cell| cell.row_json.as_str());
            Some(figures::draw(&figures::rows(cells)?))
        }
        care::SCHEMA => {
            let brief: CareBrief = open(evidence)?;
            let cells = brief.snapshot.cells_json.iter().map(String::as_str);
            Some(figures::draw(&figures::rows(cells)?))
        }
        digital::VERSION => {
            let brief: DigitalBrief = open(evidence)?;
            let cells: Vec<String> = brief.items.iter().map(Value::to_string).collect();
            Some(figures::context(&brief, &figures::rows(cells.iter().map(String::as_str))?))
        }
        scenario::RESULT => Some(scenarios::draw(&open(evidence)?, &evidence.evidence_id)),
        _ => None,
    }
}

fn open<T: DeserializeOwned>(evidence: &Evidence) -> Option<T> {
    serde_json::from_value(Value::Object(evidence.payload.clone())).ok()
}
