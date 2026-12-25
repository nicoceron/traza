//! The life of a contract as a list of days on which something happened.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::{fmt, text::together, time};

use super::{Change, Delivery, Fine, Guarantee, One, Pause};
use crate::ui::inside;

traza_kit::choice! {
    pub enum Kind {
        Signed = "firma" => "Firma",
        Started = "inicio" => "Inicio",
        Insured = "garantia" => "Garantía",
        Changed = "cambio" => "Cambio",
        Asked = "solicitud" => "Solicitud",
        Stopped = "suspension" => "Suspensión",
        Resumed = "reanudacion" => "Reanudación",
        Fined = "sancion" => "Sanción",
        Due = "fin" => "Fin",
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Event {
    pub on: NaiveDate,
    pub kind: Kind,
    pub title: String,
    pub detail: Option<String>,
}

/// What the other tables say about the contract.
#[derive(Debug, Clone, Copy, Default)]
pub struct Parts<'a> {
    pub changes: &'a [Change],
    pub pauses: &'a [Pause],
    pub guarantees: &'a [Guarantee],
    pub deliveries: &'a [Delivery],
    pub fines: &'a [Fine],
}

/// Everything that has a day, in order. Two things of the same day keep the order of the kinds.
pub fn story(one: &One, parts: &Parts) -> Vec<Event> {
    let contract = &one.contract;
    let mut events = Vec::new();
    let mut add = |on: Option<NaiveDate>, kind, title: String, detail: Option<String>| {
        if let Some(on) = on {
            events.push(Event { on, kind, title, detail });
        }
    };
    add(contract.signed, Kind::Signed, "Se firmó".into(), None);
    let starts = one.facts.starts.filter(|day| Some(*day) != contract.signed);
    add(starts, Kind::Started, "Empezó".into(), None);
    for change in parts.changes {
        let what = change.brief();
        let (day, kind, title) = match change.approved {
            Some(day) => (Some(day), Kind::Changed, what.unwrap_or_else(|| "Se modificó".into())),
            None => {
                let what = what.map_or_else(|| "un cambio".into(), |what| inside(&what));
                (change.asked, Kind::Asked, format!("Pidieron {what}"))
            }
        };
        add(day, kind, title, change.why.clone());
    }
    let mut open: Option<NaiveDate> = None;
    for pause in parts.pauses {
        let (kind, title) = match (pause.stops, open) {
            (true, None) => (Kind::Stopped, "Se suspendió".to_owned()),
            (true, Some(_)) => (Kind::Stopped, "Se alargó la suspensión".to_owned()),
            (false, None) => (Kind::Resumed, "Se reanudó".to_owned()),
            (false, Some(from)) => {
                let days = fmt::count((pause.on - from).num_days(), "día", "días");
                (Kind::Resumed, format!("Se reanudó, {days} después"))
            }
        };
        open = pause.stops.then(|| open.unwrap_or(pause.on));
        add(Some(pause.on), kind, title, pause.why.clone());
    }
    for (day, title, detail) in insured(parts.guarantees) {
        add(Some(day), Kind::Insured, title, detail);
    }
    for fine in parts.fines {
        add(fine.on, Kind::Fined, fined(fine), fine.why.clone());
    }
    let over = contract.ends.is_some_and(|day| day <= time::today());
    let end = if over { "Llegó su fecha de fin" } else { "Fecha de fin" };
    add(contract.ends, Kind::Due, end.into(), None);
    events.sort_by_key(|event| (event.on, event.kind));
    events
}

/// `Multa de $ 1.605.000, confirmado`
fn fined(fine: &Fine) -> String {
    let value = fine.value.map(|value| format!(" de {}", fmt::cop(value))).unwrap_or_default();
    let act = fine.act.as_ref().map(|act| format!(", {act}")).unwrap_or_default();
    format!("{}{value}{act}", fine.kind)
}

/// Guarantees by the day on which they arrived, because one policy covers several risks.
fn insured(guarantees: &[Guarantee]) -> Vec<(NaiveDate, String, Option<String>)> {
    let mut days: Vec<NaiveDate> = guarantees.iter().filter_map(|one| one.made).collect();
    days.sort_unstable();
    days.dedup();
    let of = |day| guarantees.iter().filter(move |one| one.made == Some(day));
    days.into_iter()
        .map(|day| {
            let mut covers: Vec<String> = of(day).map(|one| inside(&one.covers)).collect();
            covers.sort();
            covers.dedup();
            let value: Decimal = of(day).filter_map(|one| one.value).sum();
            let title =
                if covers.len() == 1 { "Presentó una garantía" } else { "Presentó garantías" };
            let title = if value.is_zero() {
                title.into()
            } else {
                format!("{title} por {}", fmt::cop(value))
            };
            (day, title, Some(format!("Cubre {}.", together(&covers, "y"))))
        })
        .collect()
}
