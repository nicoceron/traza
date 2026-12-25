//! Companies that contract together, in consortiums and temporary unions, and what they signed
//! as a group. None of it is added to the contracts of each company.

use std::collections::{BTreeMap, BTreeSet};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_kit::Result;
use traza_net::{
    Evidence, Rec, Select,
    lake::{Term, all, any, null, one_of},
};
use traza_web::App;

use super::procurement::Account;
use crate::{
    contracts::{NOT_BOUGHT, Party, Total, company, spellings},
    portal::{self, CONTRACTS, FRESH, GROUPS},
};

/// Groups of one company that a page covers.
const LIMIT: u32 = 60;
const MEMBER_ROWS: u32 = 1_000;

pub struct Group {
    /// Account of the group in SECOP II.
    pub code: String,
    pub name: String,
    pub nit: Option<String>,
    /// What kind of group it is, as written.
    pub kind: Option<String>,
    pub since: Option<NaiveDate>,
    pub members: Vec<Member>,
    /// Contracts signed by the group.
    pub total: Total,
    pub last: Option<NaiveDate>,
}

pub struct Member {
    pub party: Party,
    /// Percentage of the group.
    pub share: Option<Decimal>,
    pub leads: bool,
}

pub struct Partners {
    /// Those that signed most recently first.
    pub groups: Vec<Group>,
    pub complete: bool,
    pub evidence: Evidence,
}

/// The groups a company is part of, or the one it is. An account that another company also holds
/// does not say which of them joined.
pub async fn partners(app: &App, nit: &str, accounts: &[Account]) -> Result<Partners> {
    let accounts = accounts.iter().filter(|account| account.own());
    let own = Select::from(GROUPS)
        .columns(["codigo_grupo"])
        .group(["codigo_grupo"])
        .field(Term::Max("fecha_creaci_n_grupo".into()), "creado")
        .filter(any([
            one_of("nit_participante", spellings(nit)),
            one_of("nit_grupo", spellings(nit)),
            one_of("codigo_participante", accounts.map(|account| account.code.as_str())),
        ]))
        .desc("creado")
        .limit(LIMIT)
        .fresh(FRESH);
    let own = portal::read(app, &own).await?;
    let codes: BTreeSet<String> =
        own.rows.iter().filter_map(|row| row.string("codigo_grupo")).collect();
    let mut found =
        Partners { groups: Vec::new(), complete: own.evidence.complete, evidence: own.evidence };
    if codes.is_empty() {
        return Ok(found);
    }
    let (members, signed) = tokio::try_join!(members(app, &codes), signed(app, &codes))?;
    found.complete &= members.evidence.complete;
    let mut groups: BTreeMap<String, Group> = BTreeMap::new();
    for row in &members {
        if let Some(code) = row.string("codigo_grupo") {
            groups.entry(code.clone()).or_insert_with(|| Group::new(code, row)).add(row);
        }
    }
    for row in &signed {
        if let Some(group) = row.string("codigo_proveedor").and_then(|code| groups.get_mut(&code)) {
            group.signed(row);
        }
    }
    found.groups = groups.into_values().collect();
    found.groups.sort_by(|a, b| b.last.cmp(&a.last).then(b.since.cmp(&a.since)));
    Ok(found)
}

async fn members(app: &App, codes: &BTreeSet<String>) -> Result<traza_net::Rows> {
    let select = Select::from(GROUPS)
        .columns([
            "codigo_grupo",
            "nombre_grupo",
            "nit_grupo",
            "tipo_empresa_grupo",
            "fecha_creaci_n_grupo",
            "codigo_participante",
            "nombre_participante",
            "nit_participante",
            "participacion",
            "es_lider_del_grupo",
        ])
        .filter(one_of("codigo_grupo", codes))
        .desc("participacion")
        .limit(MEMBER_ROWS)
        .fresh(FRESH);
    portal::read(app, &select).await
}

async fn signed(app: &App, codes: &BTreeSet<String>) -> Result<traza_net::Rows> {
    let bought = any([null("estado_contrato"), !one_of("estado_contrato", NOT_BOUGHT)]);
    let select = Select::from(CONTRACTS)
        .columns(["codigo_proveedor"])
        .group(["codigo_proveedor"])
        .field(Term::CountDistinct("id_contrato".into()), "contratos")
        .field(Term::CountFilled("valor_del_contrato".into()), "con_valor")
        .sum("valor_del_contrato", "valor")
        .field(Term::Max("fecha_de_firma".into()), "ultima")
        .filter(all([one_of("codigo_proveedor", codes), bought]))
        .asc("codigo_proveedor")
        .limit(LIMIT + 1)
        .fresh(FRESH);
    portal::read(app, &select).await
}

impl Group {
    fn new(code: String, row: &Rec) -> Self {
        Self {
            code,
            name: row.string("nombre_grupo").unwrap_or_default(),
            nit: company(row, "nit_grupo"),
            kind: row.string("tipo_empresa_grupo"),
            since: row.date("fecha_creaci_n_grupo"),
            members: Vec::new(),
            total: Total::default(),
            last: None,
        }
    }

    fn add(&mut self, row: &Rec) {
        let nit = company(row, "nit_participante");
        let party = Party {
            code: row.string("codigo_participante"),
            name: row.string("nombre_participante").unwrap_or_default(),
            person: nit.is_none(),
            nit,
            group: false,
        };
        self.members.push(Member {
            party,
            share: row.decimal("participacion"),
            leads: row.flag("es_lider_del_grupo").unwrap_or(false),
        });
    }

    fn signed(&mut self, row: &Rec) {
        let count = |column: &str| row.integer(column).unwrap_or(0).max(0).unsigned_abs();
        self.total = Total {
            contracts: count("contratos"),
            priced: count("con_valor").min(count("contratos")),
            value: row.decimal("valor").unwrap_or_default(),
        };
        self.last = row.date("ultima");
    }
}
