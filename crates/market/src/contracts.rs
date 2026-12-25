//! One signed contract as SECOP II publishes it, and what can be added up from several.

use std::collections::{BTreeMap, HashSet};

use chrono::NaiveDate;
use rust_decimal::Decimal;
use traza_cases::buyer::Observation;
use traza_kit::{nit, text::fold};
use traza_net::Rec;

/// Columns every contract list reads. None of them describes a person who represents a company.
pub const COLUMNS: [&str; 26] = [
    ":id",
    "id_contrato",
    "referencia_del_contrato",
    "proceso_de_compra",
    "codigo_entidad",
    "nombre_entidad",
    "nit_entidad",
    "departamento",
    "ciudad",
    "descripcion_del_proceso",
    "codigo_de_categoria_principal",
    "tipo_de_contrato",
    "modalidad_de_contratacion",
    "estado_contrato",
    "fecha_de_firma",
    "fecha_de_inicio_del_contrato",
    "fecha_de_fin_del_contrato",
    "valor_del_contrato",
    "valor_pagado",
    "dias_adicionados",
    "codigo_proveedor",
    "tipodocproveedor",
    "documento_proveedor",
    "proveedor_adjudicado",
    "es_grupo",
    "urlproceso",
];

/// What is said of a supplier instead of its name.
const NATURAL: &str = "Persona natural";
const UNPROVED: &str = "Proveedor sin NIT de empresa";

/// States in which nothing was bought.
pub const NOT_BOUGHT: [&str; 2] = ["Borrador", "Cancelado"];

#[derive(Debug, Clone)]
pub struct Contract {
    /// The published row, for evidence.
    pub row: Rec,
    pub row_id: String,
    pub id: String,
    pub process: Option<String>,
    pub buyer: Party,
    pub supplier: Party,
    pub department: Option<String>,
    pub city: Option<String>,
    pub object: String,
    pub category: Option<String>,
    pub kind: Option<String>,
    pub way: Option<String>,
    pub status: Option<String>,
    pub signed: Option<NaiveDate>,
    pub ends: Option<NaiveDate>,
    pub value: Option<Decimal>,
    pub paid: Option<Decimal>,
    pub url: Option<String>,
}

/// A buyer or a supplier inside a contract.
#[derive(Debug, Clone)]
pub struct Party {
    /// Account of the party in SECOP II.
    pub code: Option<String>,
    pub name: String,
    /// Tax identifier without its check digit.
    pub nit: Option<String>,
    /// The party is a natural person, or nothing proves that it is a company. Its number is left
    /// at the source and its name says only that.
    pub person: bool,
    /// Several companies that contract together.
    pub group: bool,
}

impl Contract {
    /// `None` when the row does not say which contract it is or who bought.
    pub fn read(row: &Rec) -> Option<Self> {
        let id = row.string("id_contrato")?;
        let buyer = Party {
            code: row.string("codigo_entidad"),
            name: row.string("nombre_entidad")?,
            nit: company(row, "nit_entidad"),
            person: false,
            group: false,
        };
        Some(Self {
            row_id: row.string(":id").unwrap_or_else(|| id.clone()),
            id,
            process: row.string("proceso_de_compra"),
            buyer,
            supplier: Party::supplier(row),
            department: row.string("departamento"),
            city: row.string("ciudad"),
            object: row.string("descripcion_del_proceso").unwrap_or_default(),
            category: row.string("codigo_de_categoria_principal"),
            kind: row.string("tipo_de_contrato"),
            way: row.string("modalidad_de_contratacion"),
            status: row.string("estado_contrato"),
            signed: row.date("fecha_de_firma"),
            ends: row.date("fecha_de_fin_del_contrato"),
            value: row.decimal("valor_del_contrato"),
            paid: row.decimal("valor_pagado"),
            url: row
                .text("urlproceso")
                .filter(|url| Observation::official_url(url))
                .map(str::to_owned),
            row: row.clone(),
        })
    }

    pub fn bought(&self) -> bool {
        self.status.as_deref().is_none_or(|status| !NOT_BOUGHT.contains(&status))
    }

    /// Whether the end that was published comes before the signature.
    pub fn ends_before_it_starts(&self) -> bool {
        matches!((self.signed, self.ends), (Some(signed), Some(ends)) if ends < signed)
    }
}

impl Party {
    /// The supplier named in a row of contracts.
    pub fn supplier(row: &Rec) -> Self {
        let kind = row.text("tipodocproveedor").map(fold).unwrap_or_default();
        let natural = !kind.is_empty() && !kind.starts_with("nit") && kind != "no definido";
        let nit = company(row, "documento_proveedor").filter(|_| !natural);
        let group = row.flag("es_grupo").unwrap_or(false);
        let name = row.string("proveedor_adjudicado").unwrap_or_default();
        let person = natural || (nit.is_none() && !group && !name.is_empty());
        let name = match (natural, person) {
            (true, _) => NATURAL.to_owned(),
            (_, true) => UNPROVED.to_owned(),
            _ => name,
        };
        let code = row.string("codigo_proveedor").filter(|_| !person);
        Self { code, name, nit, person, group }
    }

    /// The name, or what a list calls all the ones that are not named for the same reason.
    pub fn several(&self) -> &str {
        match self.name.as_str() {
            NATURAL => "Personas naturales",
            UNPROVED => "Proveedores sin NIT de empresa",
            name => name,
        }
    }

    /// What tells a company from the others: its tax number or, without one, its account. A
    /// natural person has none, because they are only counted.
    pub fn key(&self) -> Option<String> {
        if self.person {
            return None;
        }
        self.nit.clone().or_else(|| self.code.clone()).or_else(|| Some(self.name.clone()))
    }
}

/// Reads a company number in any of its usual spellings.
pub fn company(row: &Rec, column: &str) -> Option<String> {
    row.nit(column).map(|nit| nit.base).filter(|base| is_company(base))
}

/// Companies have nine digits that start with 8 or 9. Other numbers belong to people.
pub fn is_company(base: &str) -> bool {
    base.len() == 9 && base.starts_with(['8', '9']) && base.bytes().all(|b| b.is_ascii_digit())
}

/// Ways a company number is written in public tables. A search by number asks for all of them.
pub fn spellings(base: &str) -> Vec<String> {
    let digit = nit::check_digit(base).map(|digit| digit.to_string()).unwrap_or_default();
    let dotted = traza_kit::fmt::group(base);
    vec![
        base.to_owned(),
        format!("{base}{digit}"),
        format!("{base}-{digit}"),
        dotted.clone(),
        format!("{dotted}-{digit}"),
    ]
}

/// Contracts once each. The source sometimes repeats a contract, and adding both would double
/// its value.
pub fn unique(rows: Vec<Contract>) -> (Vec<Contract>, usize) {
    let total = rows.len();
    let mut seen = HashSet::new();
    let kept: Vec<Contract> =
        rows.into_iter().filter(|contract| seen.insert(contract.id.clone())).collect();
    let repeated = total - kept.len();
    (kept, repeated)
}

/// Contracts, how many have a value and how much those add up to. Everything is in pesos,
/// the only currency SECOP II registers.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Total {
    pub contracts: u64,
    pub priced: u64,
    pub value: Decimal,
}

impl Total {
    pub fn add(&mut self, contract: &Contract) {
        self.contracts += 1;
        if let Some(value) = contract.value {
            self.priced += 1;
            self.value += value;
        }
    }

    pub fn of<'a>(contracts: impl IntoIterator<Item = &'a Contract>) -> Self {
        let mut total = Self::default();
        for contract in contracts {
            total.add(contract);
        }
        total
    }

    /// Contracts whose value the source left out.
    pub const fn unpriced(&self) -> u64 {
        self.contracts - self.priced
    }

    /// The sum, unless no contract has a value.
    pub fn known(&self) -> Option<Decimal> {
        (self.priced > 0).then_some(self.value)
    }
}

/// Totals by any key, largest value first.
pub fn by<K: Ord + Clone>(
    contracts: &[Contract],
    key: impl Fn(&Contract) -> Option<K>,
) -> Vec<(K, Total)> {
    let mut groups: BTreeMap<K, Total> = BTreeMap::new();
    for contract in contracts {
        if let Some(key) = key(contract) {
            groups.entry(key).or_default().add(contract);
        }
    }
    let mut out: Vec<(K, Total)> = groups.into_iter().collect();
    out.sort_by(|a, b| b.1.value.cmp(&a.1.value).then(b.1.contracts.cmp(&a.1.contracts)));
    out
}
