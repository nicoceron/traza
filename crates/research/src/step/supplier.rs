//! The contracts that one company signed with the State in a year, through its accounts in
//! SECOP II. A contract that nobody can attribute to it is only counted.

use rust_decimal::Decimal;
use traza_cases::buyer::Phase;
use traza_kit::{Result, nit};
use traza_market::{
    companies::procurement::{Link, Linked, Period, Procurement, of_company},
    contracts::{Contract, unique},
};
use traza_web::App;

use super::{
    Claim,
    purchases::{Buyer, name_of},
};
use crate::{
    observe::{Draft, Fact, Kind, Locator},
    run::turn::Outcome,
};

pub async fn read(app: &App, claim: &Claim) -> Result<Outcome> {
    let (supplier, year) = (claim.text("supplier")?, claim.year()?);
    let found = of_company(app, supplier, Period::year(year)).await?;
    let rows = found.signed.as_ref().map(|signed| signed.rows.as_slice()).unwrap_or_default();
    let own = rows
        .iter()
        .filter(|linked| linked.link == Link::Own)
        .filter_map(|Linked { row, .. }| Contract::read(row));
    // The table repeats some contracts.
    let (own, _) = unique(own.collect());
    let doubtful = rows.iter().filter(|linked| linked.link != Link::Own).count();
    let read = Read { found: &found, year, doubtful };
    let kept = own.len().min(claim.room());
    let whole = found.signed.as_ref().is_none_or(|signed| signed.complete && !signed.cut);
    let gap = if !found.steady || !whole {
        Some("SOURCE_PARTIAL")
    } else {
        (own.len() > kept).then_some("RESULT_TRUNCATED")
    };
    let first = read.search(&own, kept, whole);
    let rest = own.iter().take(kept).map(|contract| read.contract(contract));
    let drafts: Vec<Draft> = std::iter::once(first).chain(rest).collect();
    let live = found.evidence.iter().filter(|evidence| evidence.via == traza_net::Via::Live);
    let calls = live.count().min(claim.limits.max_source_calls as usize);
    let bytes: u64 = found.steps.iter().map(|step| step.size).sum();
    let bytes = (bytes as usize).min(claim.limits.max_bytes as usize);
    Ok(Outcome::found(drafts, gap).read(calls, rows.len(), bytes))
}

struct Read<'a> {
    found: &'a Procurement,
    year: i32,
    /// Contracts of its accounts that may belong to somebody else.
    doubtful: usize,
}

impl Read<'_> {
    fn locator(&self, record: &str) -> Locator {
        let [_, table] = &self.found.tables;
        let read = self.found.steps.iter().rev().find(|step| step.query_sha256.is_some());
        let at = read.map_or(table.read_at, |step| step.read_at);
        let source = format!("socrata:{}", table.dataset);
        let mut locator = Locator::new(source, &table.revision, at, record).url(table.url());
        locator.query_sha256 = read.and_then(|step| step.query_sha256.clone());
        locator
    }

    fn sample(&self) -> bool {
        self.found.tables.iter().any(|table| table.sample)
    }

    fn search(&self, own: &[Contract], kept: usize, whole: bool) -> Draft {
        let supplier = nit::display(&self.found.nit);
        let value: Decimal = own.iter().filter_map(|contract| contract.value).sum();
        let priced = own.iter().filter(|contract| contract.value.is_some()).count();
        let mut draft = Draft::new(
            Kind::PurchaseSearch,
            "Contratos de la empresa en SECOP II",
            self.locator(&format!("supplier:{}:{}", self.found.nit, self.year))
                .content(&own.iter().map(|contract| &contract.row_id).collect::<Vec<_>>()),
        )
        .facts([
            Fact::text("query", "NIT que se buscó", Some(&supplier)),
            Fact::text("stage", "Qué se buscó", Some(Phase::Contracts.as_str())),
            Fact::number("year", "Año", Some(self.year), ""),
            Fact::number("returned_count", "Contratos de la empresa", Some(own.len()), ""),
            Fact::number("value_cop", "Valor de esos contratos", Some(value), "COP"),
            Fact::number("priced", "Contratos con valor publicado", Some(priced), ""),
            Fact::flag("truncated", "Había más", own.len() > kept || !whole),
            Fact::number("accounts", "Cuentas en SECOP II", Some(self.found.accounts.len()), ""),
            Fact::number(
                "unattributed",
                "Contratos que podrían ser de otra empresa",
                Some(self.doubtful),
                "",
            ),
        ])
        .limits([
            "Une la empresa con sus contratos por el NIT y su cuenta en SECOP II, nunca por el nombre.",
            "El valor es el que se firmó. No dice cuánto se ha pagado.",
            "SECOP II no tiene todos los contratos del Estado.",
        ])
        .sample(self.sample());
        draft.period = Some(self.year.to_string());
        draft
    }

    fn contract(&self, contract: &Contract) -> Draft {
        let mut locator = self.locator(&contract.row_id);
        locator = locator.content(&contract.row.map());
        if let Some(url) = &contract.url {
            locator = locator.url(url.clone());
        }
        let mut draft = Draft::new(Kind::Purchase, &contract.id, locator)
            .facts([
                Fact::text("buyer_name", "Entidad que compra", Some(&contract.buyer.name)),
                Fact::text("buyer_city", "Ciudad", contract.city.as_ref()),
                Fact::text("description", "Descripción", Some(&contract.object)),
                Fact::text("classification", "Tipo", contract.kind.as_ref()),
                Fact::text("way", "Modalidad", contract.way.as_ref()),
                Fact::text("source_status", "Estado en SECOP II", contract.status.as_ref()),
                Fact::date("reference_date", "Fecha de firma", contract.signed),
                Fact::date("end_date", "Fecha de fin", contract.ends),
                Fact::number("value_cop", "Valor firmado", contract.value, "COP"),
                Fact::number("paid_cop", "Valor pagado", contract.paid, "COP"),
            ])
            .limits(["Es lo que la entidad publicó. El contrato puede haber cambiado después."])
            .sample(self.sample());
        draft.period = Some(self.year.to_string());
        draft.event_date = contract.signed;
        let buyer = Buyer {
            name: &contract.buyer.name,
            nit: contract.buyer.nit.as_deref(),
            department: contract.department.as_deref(),
        };
        let key = format!("record:{}:{}", self.found.tables[1].dataset, contract.row_id);
        let record = format!("{} {}", name_of(Phase::Contracts), contract.id);
        buyer.of(&mut draft, &key, &record);
        draft
    }
}
