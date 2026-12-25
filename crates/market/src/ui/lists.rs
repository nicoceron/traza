//! What an official list said, on a page and in the evidence of a case.

use traza_kit::{fmt, text::capital, time};
use traza_web::{
    Html, html,
    ui::{self, Line},
};

use super::parts::outside;
use crate::lists::{List, Record, State, day, gap, ofac, spanish};

/// The answer of a list, always in words.
pub fn result(state: State) -> Html {
    let line = match state {
        State::Found => Line::Review,
        State::Clear => Line::Rule,
        State::Partial | State::Unread => Line::Missing,
        State::Other => Line::Excluded,
    };
    ui::line_with(line, state.label())
}

/// One record with the reasons to believe, and to doubt, that it is the one being checked.
pub fn record(list: &List, record: &Record) -> Html {
    html! {
        div.stack.tight {
            div {
                h3 { (record.matched_name) }
                div.row {
                    @if let Some(link) = record.link() { (ui::line_with(Line::Review, link.label())) }
                    span.muted { (list.name()) }
                }
            }
            @if let Some(reason) = reason(list, record) { p { (reason) } }
            div.cols {
                (reasons("Por qué puede ser", &record.why))
                (reasons("Por qué puede no ser", &record.against))
            }
            (ui::facts(facts(record)))
            @if let Some(url) = &record.url { p { (outside(url, "Ver la decisión en su fuente")) } }
        }
    }
}

fn reasons(title: &str, reasons: &[String]) -> Html {
    html! {
        @if !reasons.is_empty() {
            div {
                strong { (title) }
                ul { @for reason in reasons { li { (reason) } } }
            }
        }
    }
}

/// Why it is on the list, in words when the list only gives a code.
fn reason(list: &List, record: &Record) -> Option<String> {
    let reason = record.reason.as_deref().filter(|text| !text.is_empty())?;
    let text = match list.id {
        "OFAC_SDN" => ofac::programmes(reason),
        "UN_SECURITY_COUNCIL" => format!("Régimen de sanciones {reason}"),
        _ => capital(reason),
    };
    Some(format!("{}.", text.trim_end_matches('.')))
}

fn facts(record: &Record) -> Vec<(&'static str, Html)> {
    let day = |text: &str| day(text).map_or_else(|| text.to_owned(), time::date);
    let rows = [
        ("Desde", record.listed_on.as_deref().map(day)),
        ("Hasta", record.until.map(time::date)),
        ("Quién lo decidió", record.authority.clone()),
        ("Estado", record.state.clone()),
        ("Valor", record.amount_cop.map(fmt::cop)),
        ("País", record.country.as_deref().map(spanish)),
        ("Número", record.number.clone()),
        ("Referencia", record.reference.clone()),
    ];
    rows.into_iter().filter_map(|(name, value)| Some((name, html! { (value?) }))).collect()
}

/// What an answer leaves out, one sentence for each code.
pub fn gaps(codes: &[String]) -> Html {
    html! {
        @for code in codes { small { (gap(code)) } }
    }
}
