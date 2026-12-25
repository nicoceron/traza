//! One contract by its number.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_kit::{Result, text::fold};
use traza_net::{Evidence, Rec, Select, lake::eq};
use traza_web::App;

use crate::{
    contracts::{COLUMNS, Contract},
    names::sentence,
    portal::{self, CONTRACTS, FRESH},
};

/// What only the page of a contract asks for. The table also has who signs, who supervises and
/// where the money is paid, and none of that is ever read.
const MORE: [&str; 9] = [
    "objeto_del_contrato",
    "justificacion_modalidad_de",
    "duraci_n_del_contrato",
    "origen_de_los_recursos",
    "valor_facturado",
    "valor_pendiente_de_pago",
    "liquidaci_n",
    "el_contrato_puede_ser_prorrogado",
    "ultima_actualizacion",
];

/// The contract and what its row says beyond the columns of every list.
#[derive(Debug, Clone)]
pub struct One {
    pub contract: Contract,
    pub facts: Facts,
    pub evidence: Evidence,
}

#[derive(Debug, Clone, Default)]
pub struct Facts {
    /// How the body calls it.
    pub reference: Option<String>,
    pub object: Option<String>,
    /// Why it was bought in that way.
    pub why: Option<String>,
    pub starts: Option<NaiveDate>,
    pub duration: Option<String>,
    pub funds: Option<String>,
    pub billed: Option<Decimal>,
    pub pending: Option<Decimal>,
    pub liquidated: Option<bool>,
    pub extendable: Option<bool>,
    pub updated: Option<NaiveDate>,
}

impl Facts {
    fn read(row: &Rec) -> Self {
        Self {
            reference: row.string("referencia_del_contrato"),
            object: row.known("objeto_del_contrato").map(sentence),
            why: row.known("justificacion_modalidad_de").map(sentence),
            starts: row.date("fecha_de_inicio_del_contrato"),
            duration: row.known("duraci_n_del_contrato").map(spelled),
            funds: row.known("origen_de_los_recursos").map(sentence),
            billed: row.decimal("valor_facturado"),
            pending: row.decimal("valor_pendiente_de_pago"),
            liquidated: row.flag("liquidaci_n"),
            extendable: row.flag("el_contrato_puede_ser_prorrogado"),
            updated: row.date("ultima_actualizacion"),
        }
    }
}

/// `317 Dia(s)` as a person writes it.
fn spelled(text: &str) -> String {
    let mut words = text.split_whitespace();
    let (Some(number), Some(unit), None) = (words.next(), words.next(), words.next()) else {
        return text.to_owned();
    };
    let one = number == "1";
    let unit = match fold(unit).as_str() {
        "dia(s)" | "dia" | "dias" => ["días", "día"],
        "semana(s)" | "semana" | "semanas" => ["semanas", "semana"],
        "mes(es)" | "mes" | "meses" => ["meses", "mes"],
        "ano(s)" | "ano" | "anos" => ["años", "año"],
        _ => return text.to_owned(),
    };
    format!("{number} {}", unit[usize::from(one)])
}

/// The contract with a number of SECOP II, as `CO1.PCCNTR.1234567`.
pub async fn one(app: &App, id: &str) -> Result<Option<One>> {
    let select = Select::from(CONTRACTS)
        .columns(COLUMNS)
        .columns(MORE)
        .filter(eq("id_contrato", id))
        .desc("ultima_actualizacion")
        .limit(10)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let found = rows.rows.iter().find_map(|row| Some((Contract::read(row)?, Facts::read(row))));
    Ok(found.map(|(contract, facts)| One { contract, facts, evidence: rows.evidence }))
}
