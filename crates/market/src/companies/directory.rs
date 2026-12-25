//! What each public directory says about a company.
//!
//! Two descriptions are never merged, even when they carry the same number: each one keeps its
//! source, its name as written and the day it was read.

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use traza_kit::{
    At, Result, nit, sha256,
    text::{fold, words},
};
use traza_net::{
    Evidence, Expr, Rec, Rows, Select,
    lake::{all, eq, has, one_of},
};
use traza_web::App;

use crate::{
    contracts::{is_company, spellings},
    places,
    portal::{self, FRESH, LARGE, PROVIDERS, Publication, REGISTRY, whole},
};

traza_kit::choice! {
    /// A public directory of companies, by the name its records carry.
    pub enum Directory {
        Registry = "www.datos.gov.co:c82u-588k" => "Registro mercantil",
        Suppliers = "www.datos.gov.co:qmzu-gj57" => "Proveedores registrados en SECOP II",
        Largest = "www.datos.gov.co:6cat-2gcs" => "Empresas más grandes, Supersociedades",
    }
}

/// Rows of one directory that a search looks at before choosing the best.
pub const POOL: u32 = 200;

/// Legal forms of the registry that are companies: code and label, which must agree. People,
/// non-profits and rows without a form stay out.
const COMPANY_FORMS: [(&str, &str); 11] = [
    ("03", "SOCIEDAD LIMITADA"),
    ("04", "SOCIEDAD ANONIMA"),
    ("05", "SOCIEDAD COLECTIVA"),
    ("06", "SOCIEDAD EN COMANDITA SIMPLE"),
    ("07", "SOCIEDAD EN COMANDITA POR ACCIONES"),
    ("08", "SOCIEDAD EXTRANJERA"),
    ("09", "EMPRESAS ASOCIATIVAS DE TRABAJO"),
    ("10", "EMPRESAS UNIPERSONALES"),
    ("11", "SOCIEDAD AGRARIA DE TRANSFORMACIÓN"),
    ("13", "EMPRESAS INDUSTRIALES Y COMERCIALES DEL ESTADO"),
    ("16", "SOCIEDADES POR ACCIONES SIMPLIFICADAS SAS"),
];

/// One company exactly as one directory describes it.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Company {
    pub candidate_id: String,
    pub directory: Directory,
    pub name: String,
    /// Tax number without its check digit.
    pub nit: String,
    /// Check digit that the directory declares. A wrong one leaves the row out.
    pub check_digit: Option<u32>,
    /// Years in which the directory lists it.
    pub years: Vec<i32>,
    /// Other names under the same number in the same directory.
    pub other_names: Vec<String>,
    pub rows: u32,
    pub profile: Profile,
    /// Version of the directory it was read from.
    pub revision: String,
    /// Digest of the answer that contained it.
    pub page_sha256: String,
    pub observed_at: At,
    /// It is made up, for a demonstration.
    #[serde(default)]
    pub sample: bool,
}

/// Facts that some directories add. None of them describes a person.
#[derive(Debug, Clone, Default, PartialEq, Serialize, Deserialize)]
pub struct Profile {
    pub city: Option<String>,
    pub department: Option<String>,
    /// Chamber of commerce that keeps its registration.
    pub chamber: Option<String>,
    /// CIIU code of its main activity.
    pub activity: Option<String>,
    pub legal_form: Option<String>,
    /// State of its registration, as written.
    pub status: Option<String>,
    pub registered_on: Option<NaiveDate>,
    pub renewed: Option<i32>,
    pub registration: Option<String>,
    /// Account in SECOP II.
    pub account: Option<String>,
    /// Several companies that contract together.
    pub group: bool,
}

impl Company {
    /// Whether its registration is in force. `None` when the directory does not say.
    pub fn active(&self) -> Option<bool> {
        let status = fold(self.profile.status.as_deref()?);
        Some(matches!(status.as_str(), "activa" | "cuenta activa"))
    }

    /// Whether its name is written in capitals only, which reads worse than the same name in
    /// another directory.
    pub fn in_capitals(&self) -> bool {
        !self.name.chars().any(char::is_lowercase)
    }

    /// Where it is, as far as its directory says. The registry only names the chamber of
    /// commerce that keeps the registration, which serves several towns.
    pub fn place(&self) -> Option<String> {
        let chamber = || Some(format!("Cámara de comercio de {}", self.profile.chamber.as_ref()?));
        self.town().or_else(chamber)
    }

    pub fn town(&self) -> Option<String> {
        places::located(self.profile.city.as_deref(), self.profile.department.as_deref())
    }
}

/// Why Traza does not use a row of a directory, by the code it was left out with. It completes
/// "porque".
pub fn why_left_out(code: &str) -> &'static str {
    match code {
        "invalid_dv" => "su dígito de verificación no corresponde al NIT",
        "unreviewed_legal_form" => {
            "no es una sociedad, sino otro tipo de organización, como una fundación o una cooperativa"
        }
        "missing_registration" => "no trae matrícula ni cuenta",
        "invalid_nit" => "no trae un NIT de empresa",
        _ => "no trae un nombre que se pueda leer",
    }
}

/// What one directory answered.
pub struct Reading {
    pub directory: Directory,
    pub companies: Vec<Company>,
    pub evidence: Evidence,
    pub revision: String,
    pub sample: bool,
    /// Rows that could not be used, by reason.
    pub left_out: BTreeMap<&'static str, u64>,
}

impl Directory {
    pub const fn table(self) -> &'static str {
        match self {
            Self::Registry => REGISTRY,
            Self::Suppliers => PROVIDERS,
            Self::Largest => LARGE,
        }
    }

    /// Its name in the middle of a sentence.
    pub const fn spoken(self) -> &'static str {
        match self {
            Self::Registry => "el registro mercantil",
            Self::Suppliers => "el registro de proveedores de SECOP II",
            Self::Largest => "la lista de empresas más grandes de Supersociedades",
        }
    }

    /// Address where a person can open the directory.
    pub fn page(self) -> String {
        portal::page(self.table())
    }

    pub const fn name_column(self) -> &'static str {
        match self {
            Self::Registry => "razon_social",
            Self::Suppliers => "nombre",
            Self::Largest => "raz_n_social",
        }
    }

    /// Published name of what the directory covers.
    pub const fn scope(self) -> &'static str {
        match self {
            Self::Registry => "reviewed_company_forms_only",
            Self::Suppliers => "secop2_registered_suppliers_only",
            Self::Largest => "supersoc_largest_companies_publication_only",
        }
    }

    const fn columns(self) -> &'static [&'static str] {
        match self {
            Self::Registry => &[
                "codigo_camara",
                "camara_comercio",
                "matricula",
                "razon_social",
                "nit",
                "digito_verificacion",
                "cod_ciiu_act_econ_pri",
                "fecha_matricula",
                "ultimo_ano_renovado",
                "codigo_organizacion_juridica",
                "organizacion_juridica",
                "estado_matricula",
            ],
            Self::Suppliers => &[
                "codigo",
                "nombre",
                "nit",
                "es_grupo",
                "esta_activa",
                "fecha_creacion",
                "departamento",
                "municipio",
                "tipo_empresa",
            ],
            Self::Largest => &[
                "nit",
                "raz_n_social",
                "departamento_domicilio",
                "ciudad_domicilio",
                "ciiu",
                "a_o_de_corte",
            ],
        }
    }

    /// Rows that describe companies.
    fn companies(self) -> Option<Expr> {
        match self {
            Self::Registry => Some(all([
                eq("codigo_categoria_matricula", "01"),
                one_of("codigo_organizacion_juridica", COMPANY_FORMS.map(|(code, _)| code)),
            ])),
            Self::Suppliers => Some(eq("es_entidad", "No")),
            Self::Largest => None,
        }
    }

    /// Rows whose name contains a text.
    pub fn named(self, text: &str) -> Expr {
        has(self.name_column(), text)
    }

    /// Rows with one of these numbers, in any of the ways they are written.
    pub fn numbered(self, bases: &[String]) -> Expr {
        let written: Vec<String> = bases.iter().flat_map(|base| spellings(base)).collect();
        if self == Self::Largest {
            let mut numbers: Vec<i64> =
                written.iter().filter_map(|text| text.parse().ok()).collect();
            numbers.sort_unstable();
            numbers.dedup();
            return one_of("nit", numbers);
        }
        one_of("nit", written)
    }

    /// The question for the companies that a condition selects.
    fn question(self, wanted: Expr, limit: u32) -> Select {
        Select::from(self.table())
            .columns(self.columns().iter().copied())
            .filter(wanted)
            .filter_if(self.companies())
            .limit(limit)
            .fresh(FRESH)
    }

    fn by_name(self, wanted: Expr, limit: u32) -> Select {
        self.question(wanted, limit).asc(self.name_column()).asc("nit")
    }

    fn reading(self, rows: Rows, publication: &Publication) -> Reading {
        let mut reading = Reading {
            directory: self,
            companies: Vec::new(),
            evidence: rows.evidence,
            revision: publication.version(),
            sample: publication.sample,
            left_out: BTreeMap::new(),
        };
        for row in &rows.rows {
            match self.describe(row, &reading) {
                Ok(company) => reading.keep(company),
                Err(reason) => *reading.left_out.entry(reason).or_default() += 1,
            }
        }
        reading.name_conflicts();
        reading
    }

    /// Reads the companies that a condition selects.
    pub async fn read(self, app: &App, wanted: Expr, limit: u32) -> Result<Reading> {
        self.answer(app, self.by_name(wanted, limit)).await
    }

    async fn answer(self, app: &App, select: Select) -> Result<Reading> {
        let rows = portal::read(app, &select).await?;
        Ok(self.reading(rows, &portal::publication(app, self.table(), 3600).await?))
    }

    /// Companies kept here that a condition selects, without asking the source. A table that is
    /// too large to look through at once answers nothing.
    pub fn stored(self, app: &App, wanted: Expr, limit: u32) -> Result<Vec<Company>> {
        let Some(table) = portal::small(app, self.table())? else { return Ok(Vec::new()) };
        let rows = table.select(&self.by_name(wanted, limit))?;
        Ok(self.reading(rows, &portal::described(&table)).companies)
    }

    /// How many companies that a condition selects have each value of a column, most first.
    pub async fn tally(self, app: &App, column: &str, wanted: Expr) -> Result<Vec<(String, u64)>> {
        let select = Select::from(self.table())
            .columns([column])
            .group([column])
            .count("empresas")
            .filter(wanted)
            .filter_if(self.companies())
            .desc("empresas")
            .limit(200)
            .fresh(FRESH);
        let rows = portal::read(app, &select).await?;
        let value =
            |row: &Rec| Some((row.string(column)?, row.integer("empresas")?.max(0).unsigned_abs()));
        Ok(rows.rows.iter().filter_map(value).collect())
    }

    fn describe(self, row: &Rec, reading: &Reading) -> std::result::Result<Company, &'static str> {
        let name = row.string(self.name_column()).ok_or("unusable_source_name")?;
        let letters = name.chars().any(char::is_alphabetic) && name.chars().count() <= 500;
        let nit = row.text("nit").map(|text| whole(text).unwrap_or(text)).and_then(nit::parse);
        let nit = nit.map(|nit| nit.base).filter(|nit| is_company(nit)).ok_or("invalid_nit")?;
        if !letters {
            return Err("unusable_source_name");
        }
        let blank = Company {
            candidate_id: String::new(),
            directory: self,
            name,
            nit,
            check_digit: None,
            years: Vec::new(),
            other_names: Vec::new(),
            rows: 1,
            profile: Profile::default(),
            revision: reading.revision.clone(),
            page_sha256: reading.evidence.sha256.clone(),
            observed_at: reading.evidence.fetched_at,
            sample: reading.sample,
        };
        match self {
            Self::Registry => registered(row, blank),
            Self::Suppliers => supplier(row, blank),
            Self::Largest => Ok(largest(row, blank)),
        }
    }
}

/// Active companies of the registry with one of these CIIU codes.
pub fn active_in(codes: &[String]) -> Expr {
    all([one_of("cod_ciiu_act_econ_pri", codes), eq("estado_matricula", "ACTIVA")])
}

/// Active companies with an activity, the ones that renewed their registration last first.
pub async fn latest(app: &App, activity: &str, limit: u32) -> Result<Reading> {
    let registry = Directory::Registry;
    let select = registry.question(active_in(&[activity.to_owned()]), limit);
    registry.answer(app, select.desc("ultimo_ano_renovado").asc("nit")).await
}

impl Reading {
    /// Adds a row. Several years of one description are one company.
    fn keep(&mut self, company: Company) {
        let same = |known: &&mut Company| known.candidate_id == company.candidate_id;
        match self.companies.iter_mut().find(same) {
            Some(known) => {
                known.rows += 1;
                known.years.extend(&company.years);
                known.years.sort_unstable();
                known.years.dedup();
                if known.years.last() == company.years.last() {
                    known.profile = company.profile;
                }
            }
            None => self.companies.push(company),
        }
    }

    /// Adds the companies of another answer of the same directory.
    pub fn join(&mut self, other: Self) {
        for company in other.companies {
            if !self.companies.iter().any(|known| known.candidate_id == company.candidate_id) {
                self.companies.push(company);
            }
        }
        for (reason, count) in other.left_out {
            *self.left_out.entry(reason).or_default() += count;
        }
        self.name_conflicts();
    }

    /// Notes the numbers that this directory lists under more than one name.
    fn name_conflicts(&mut self) {
        let mut names: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for company in &self.companies {
            names.entry(company.nit.clone()).or_default().push(company.name.clone());
        }
        for company in &mut self.companies {
            let own = words(&company.name);
            let others = names.get(&company.nit).into_iter().flatten();
            company.other_names = others.filter(|name| words(name) != own).cloned().collect();
            company.other_names.dedup();
        }
    }
}

/// Identifies a description by what the directory publishes, so the same row always has the
/// same identifier.
fn identify(parts: &[&str]) -> String {
    let text = serde_json::to_string(parts).unwrap_or_default();
    format!("company-candidate-{}", sha256(&text))
}

fn registered(row: &Rec, mut company: Company) -> std::result::Result<Company, &'static str> {
    let text = |column: &str| row.string(column);
    let (Some(chamber), Some(registration)) = (text("codigo_camara"), text("matricula")) else {
        return Err("missing_registration");
    };
    let form = (text("codigo_organizacion_juridica"), text("organizacion_juridica"));
    let known = |(code, label): &(&str, &str)| {
        form.0.as_deref() == Some(code) && form.1.as_deref() == Some(label)
    };
    if !COMPANY_FORMS.iter().any(known) {
        return Err("unreviewed_legal_form");
    }
    let declared = text("digito_verificacion").and_then(|digit| digit.parse::<u32>().ok());
    if declared.is_none() || declared != nit::check_digit(&company.nit) {
        return Err("invalid_dv");
    }
    company.check_digit = declared;
    let digit = declared.unwrap_or_default().to_string();
    let source = Directory::Registry.as_str();
    company.candidate_id =
        identify(&[source, &chamber, &registration, &company.nit, &digit, &company.name]);
    company.profile = Profile {
        activity: text("cod_ciiu_act_econ_pri"),
        legal_form: form.1,
        status: text("estado_matricula"),
        registered_on: row.text("fecha_matricula").and_then(compact_date),
        renewed: row.integer("ultimo_ano_renovado").and_then(|year| year.try_into().ok()),
        chamber: row.text("camara_comercio").map(places::town),
        registration: Some(registration),
        ..Profile::default()
    };
    Ok(company)
}

fn supplier(row: &Rec, mut company: Company) -> std::result::Result<Company, &'static str> {
    let account = row.string("codigo").ok_or("missing_registration")?;
    let source = Directory::Suppliers.as_str();
    company.candidate_id = identify(&[source, &account, &company.nit, &company.name]);
    company.profile = Profile {
        city: row.text("municipio").map(places::town),
        department: row.text("departamento").map(places::usual),
        legal_form: row.string("tipo_empresa"),
        status: row
            .flag("esta_activa")
            .map(|on| if on { "Cuenta activa" } else { "Cuenta inactiva" }.to_owned()),
        registered_on: row.date("fecha_creacion"),
        account: Some(account),
        group: row.flag("es_grupo").unwrap_or(false),
        ..Profile::default()
    };
    Ok(company)
}

fn largest(row: &Rec, mut company: Company) -> Company {
    let source = Directory::Largest.as_str();
    company.candidate_id = identify(&[source, &company.nit, &company.name]);
    company.years =
        row.integer("a_o_de_corte").and_then(|year| i32::try_from(year).ok()).into_iter().collect();
    company.profile = Profile {
        city: row.string("ciudad_domicilio").map(|text| city(&text)),
        department: row.text("departamento_domicilio").map(places::usual),
        activity: row.string("ciiu").map(|code| code.trim_end_matches(".0").to_owned()),
        ..Profile::default()
    };
    company
}

/// `CALI-VALLE` names the city and its department together.
fn city(text: &str) -> String {
    places::town(text.split('-').next().unwrap_or(text))
}

/// The registry writes days as `20140520`.
pub fn compact_date(text: &str) -> Option<NaiveDate> {
    NaiveDate::parse_from_str(text.get(..8)?, "%Y%m%d").ok()
}
