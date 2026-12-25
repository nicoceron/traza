//! Invoices of companies as SECOP II registers them. The table also says who supervises and who
//! approves each payment, and none of those columns is ever asked for.

use std::collections::{BTreeMap, HashSet};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Serialize;
use traza_kit::{Result, nit, text::fold, time};
use traza_net::{
    Evidence, Rec, Rows, Select,
    lake::{Term, all, any, company, eq, gte, null},
};
use traza_web::App;

use super::pace::{Pace, Span, Wait, day_of, wait_of};
use crate::{
    buyers::search::rows_of,
    portal::{self, FRESH, PAYMENTS},
};

const COLUMNS: [&str; 12] = [
    ":id",
    "id_del_contrato",
    "referencia_contrato",
    "id_de_pago",
    "numero_de_factura",
    "estado",
    "fecha_de_recepcion",
    "fecha_real_de_pago",
    "valor_total_de_la_factura",
    "valor_a_pagar",
    "documento_proveedor",
    "nombre_proveedor",
];
/// Most rows of one answer.
const LIMIT: u32 = 50_000;

/// One invoice of a company.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Invoice {
    pub contract: Option<String>,
    /// How the body calls the contract.
    pub reference: Option<String>,
    pub number: Option<String>,
    pub supplier: String,
    pub nit: String,
    pub state: Option<String>,
    pub received: Option<NaiveDate>,
    pub paid: Option<NaiveDate>,
    pub value: Option<Decimal>,
}

impl Invoice {
    /// `None` when the supplier does not have the number of a company.
    fn read(row: &Rec) -> Option<Self> {
        let amount = |column| row.decimal(column).filter(|value| !value.is_zero());
        Some(Self {
            nit: nit::company(row.text("documento_proveedor")?)?,
            contract: row.string("id_del_contrato"),
            reference: row.string("referencia_contrato"),
            number: row.string("numero_de_factura"),
            supplier: row.string("nombre_proveedor").unwrap_or_default(),
            state: row.string("estado"),
            received: row.date("fecha_de_recepcion"),
            paid: row.date("fecha_real_de_pago"),
            value: amount("valor_total_de_la_factura").or_else(|| amount("valor_a_pagar")),
        })
    }

    /// Whether its state says that nobody was going to pay it.
    pub fn void(&self) -> bool {
        self.state.as_deref().is_some_and(void)
    }

    /// Days that it waited, when both dates make sense.
    pub fn days(&self) -> Option<u32> {
        let days = (self.paid? - self.received?).num_days();
        u32::try_from(days).ok()
    }
}

/// States in which an invoice was not going to be paid.
pub(super) fn void(state: &str) -> bool {
    let state = fold(state);
    ["rechaz", "borrador", "cancel", "anul", "devuel"].iter().any(|word| state.contains(word))
}

/// Invoices once each, the last received first.
#[derive(Debug, Clone)]
pub struct Invoices {
    pub items: Vec<Invoice>,
    pub evidence: Evidence,
}

impl Invoices {
    /// The source sometimes repeats a payment.
    fn read(rows: Rows) -> Self {
        let mut seen = HashSet::new();
        let own = |row: &&Rec| {
            let payment = row.known("id_de_pago").zip(row.known("id_del_contrato"));
            let payment = payment.filter(|(payment, _)| *payment != "0");
            payment.is_none_or(|(payment, contract)| {
                seen.insert((contract.to_owned(), payment.to_owned()))
            })
        };
        let items = rows.rows.iter().filter(own).filter_map(Invoice::read).collect();
        Self { items, evidence: rows.evidence }
    }

    pub fn pace(&self, span: Span) -> Pace {
        Pace::of(&self.items, span)
    }

    /// Those of a period: the ones that waited longest first, then the ones that still wait and
    /// at the end the ones that do not count.
    pub fn of(&self, span: Span) -> Vec<&Invoice> {
        let today = time::today();
        let own = |invoice: &&Invoice| day_of(invoice, today).is_some_and(|day| span.has(day));
        let mut items: Vec<&Invoice> = self.items.iter().filter(own).collect();
        items.sort_by_key(|invoice| {
            let wait = wait_of(invoice, today);
            let known = Wait::KNOWN.contains(&wait);
            let days = invoice.days().filter(|_| known).unwrap_or_default();
            (!known, (!known).then_some(wait), std::cmp::Reverse(days), invoice.received)
        });
        items
    }
}

/// The invoices that companies gave to one body: all of them, or the ones of a period.
pub async fn of_buyer(app: &App, key: &str, span: Option<Span>) -> Result<Invoices> {
    let from = span.map(|span| span.bounds().0);
    let recent =
        from.map(|from| any([gte("fecha_real_de_pago", from), gte("fecha_de_recepcion", from)]));
    let select = invoices(rows_of(&[key.to_owned()], true, "nombre_entidad")).filter_if(recent);
    Ok(Invoices::read(portal::read(app, &select).await?))
}

/// The invoices of one contract.
pub async fn of_contract(app: &App, contract: &str) -> Result<Invoices> {
    let select = invoices(eq("id_del_contrato", contract));
    Ok(Invoices::read(portal::read(app, &select).await?))
}

fn invoices(filter: traza_net::Expr) -> Select {
    Select::from(PAYMENTS)
        .columns(COLUMNS)
        .filter(all([filter, company("documento_proveedor")]))
        .desc("fecha_de_recepcion")
        .asc(":id")
        .limit(LIMIT)
        .fresh(FRESH)
}

/// How long several bodies took in the last twelve months, by the key of each one. The source
/// counts the invoices, so a body with thousands of them costs as little as the others.
pub async fn paces_of(
    app: &App,
    keys: &[String],
) -> Result<(BTreeMap<String, Pace>, Vec<Evidence>)> {
    let (from, _) = Span::Last.bounds();
    let who = "codigo_entidad";
    let select = Select::from(PAYMENTS)
        .columns([who, "estado"])
        .group([who, "estado"])
        .group_term(Term::Day("fecha_de_recepcion".into()), "recibida")
        .group_term(Term::Day("fecha_real_de_pago".into()), "pagada")
        .count("filas")
        .filter(all([
            rows_of(keys, true, "nombre_entidad"),
            company("documento_proveedor"),
            gte("fecha_real_de_pago", from),
            !null("fecha_de_recepcion"),
        ]))
        .limit(LIMIT)
        .fresh(FRESH);
    let rows = portal::read(app, &select).await?;
    let mut found: BTreeMap<String, Pace> = BTreeMap::new();
    // With the end missing nobody would know whose invoices those were.
    if !rows.evidence.complete {
        return Ok((found, Vec::new()));
    }
    let today = time::today();
    for row in &rows {
        let days = row.date("recibida").zip(row.date("pagada"));
        let days = days.filter(|(_, paid)| *paid <= today);
        let days =
            days.and_then(|(received, paid)| u32::try_from((paid - received).num_days()).ok());
        let (Some(days), Some(key)) = (days, row.string(who)) else { continue };
        if !row.text("estado").is_some_and(void) {
            let invoices = row.integer("filas").unwrap_or_default();
            found.entry(key).or_default().wait(days, invoices.unsigned_abs() as u32);
        }
    }
    Ok((found, vec![rows.evidence]))
}
