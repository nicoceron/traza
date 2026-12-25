//! What became of each company of a batch, for its page and for the file that people download.

use std::collections::HashMap;

use traza_cases::Cases;
use traza_db::Tx;
use traza_kit::{Result, choice, text::together, time};
use traza_reports::tabular;
use traza_source::usage;

use super::{Batch, Item, ItemState, start::written};
use crate::said::{self, Said, Verdict};

choice! {
    /// Which companies of a batch to look at.
    pub enum Shown {
        Open = "coincidencias" => "Posibles coincidencias",
        On = "en-listas" => "En alguna lista",
        Clean = "sin-coincidencias" => "Sin coincidencias",
        Failed = "fallidas" => "No se pudieron revisar",
        Left = "pendientes" => "Por revisar",
    }
}

/// One row, with what its case says today.
pub struct Line {
    pub item: Item,
    /// `None` when the person cannot open the case.
    pub said: Option<Said>,
    /// What somebody had written for this company.
    pub written: Option<String>,
}

impl Line {
    fn verdict(&self) -> Verdict {
        self.said.as_ref().map_or(Verdict::Nothing, Said::verdict)
    }

    /// Whether the lists were asked in this batch, even if some did not answer.
    pub fn asked(&self) -> bool {
        matches!(self.item.state, ItemState::Succeeded | ItemState::Failed)
    }
}

impl Shown {
    pub fn has(self, line: &Line) -> bool {
        match self {
            Self::Open => line.asked() && line.verdict() == Verdict::Open,
            Self::On => line.asked() && line.verdict() == Verdict::On,
            Self::Clean => {
                line.item.state == ItemState::Succeeded && line.verdict() == Verdict::Clean
            }
            Self::Failed => line.item.state == ItemState::Failed,
            Self::Left => matches!(
                line.item.state,
                ItemState::Pending | ItemState::Running | ItemState::Cancelled
            ),
        }
    }
}

/// Every company of a batch in its order. A row that repeats another says nothing new.
pub fn lines(tx: &Tx, cases: &Cases, batch: &Batch) -> Result<Vec<Line>> {
    let mut texts: HashMap<String, String> = written(tx, &batch.batch_id)?.into_iter().collect();
    let items = batch.items.iter().filter(|item| item.state != ItemState::Duplicate);
    let said = said::many(tx, cases, items.clone().map(|item| item.row.case_id.as_str()))?;
    let mut said: HashMap<String, Said> =
        said.into_iter().map(|said| (said.case_id.clone(), said)).collect();
    Ok(items
        .map(|item| Line {
            said: said.remove(&item.row.case_id),
            written: texts.remove(&item.row.row_id),
            item: item.clone(),
        })
        .collect())
}

const HEADERS: [&str; 9] = [
    "Empresa",
    "NIT",
    "Lo que se escribió",
    "Resultado",
    "Posible coincidencia en",
    "Confirmada en",
    "Listas sin leer",
    "Leída el",
    "Por qué no se pudo revisar",
];
const WIDTHS: [u32; 9] = [42, 20, 30, 24, 40, 40, 40, 20, 40];

fn result(line: &Line) -> &'static str {
    match line.verdict() {
        _ if !line.asked() => line.item.state.label(),
        Verdict::Open => "Posible coincidencia",
        Verdict::On => "Está en una lista",
        Verdict::Clean => "Sin coincidencias",
        Verdict::Nothing => "Sin respuesta",
    }
}

fn cells(line: &Line) -> Vec<String> {
    let closed = || Said { company: "Un caso que no puedes abrir".into(), ..Said::default() };
    let said = line.said.clone().unwrap_or_else(closed);
    let unread: Vec<&str> = said.unread.iter().map(|(_, name)| name.as_str()).collect();
    let why = line.item.error_code.as_deref().map(|code| usage::why(code).unwrap_or(code));
    vec![
        said.company,
        said.nit.unwrap_or_default(),
        line.written.clone().unwrap_or_default(),
        result(line).to_owned(),
        together(&said.open, "y"),
        together(&said.on, "y"),
        together(&unread, "y"),
        said.read_at.map(time::moment).unwrap_or_default(),
        why.unwrap_or_default().to_owned(),
    ]
}

/// The results as an Excel file, one row for each company.
pub fn workbook(lines: &[Line]) -> Result<Vec<u8>> {
    let rows: Vec<Vec<String>> = std::iter::once(HEADERS.map(str::to_owned).to_vec())
        .chain(lines.iter().map(cells))
        .collect();
    tabular::workbook("Empresas", &WIDTHS, &rows)
}
