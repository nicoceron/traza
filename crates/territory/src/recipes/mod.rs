//! Five reviewed questions about a department and a year, answered by counting the rows of a
//! public table. The names, units and limits of each one travel in saved evidence, so their
//! text never changes; pages use plainer words.

mod answer;
mod context;
mod read;
mod rows;

use std::collections::BTreeMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_net::lake::{Select, Term, all, eq, gte, lt};

pub use answer::{Answer, Comparison, Delivery, Receipt, Record, Row, Standing};
pub use context::Context;
pub use read::{kept, read};

use crate::places::{self, Place};

pub const VERSION: &str = "decision-reads/4";
pub const YEARS: [i32; 4] = [2022, 2023, 2024, 2025];
const MAX_GROUPS: usize = 1_000;
/// Seconds an answer counts as current.
const FRESH: u64 = 6 * 3_600;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Subject {
    Crops,
    Tourism,
    Contracts,
}

/// One reviewed question.
#[derive(Debug)]
pub struct Recipe {
    pub id: &'static str,
    pub title: &'static str,
    /// Words people use when they look for it.
    pub words: &'static str,
    pub dataset: &'static str,
    pub subject: Subject,
    /// Column of the source and its name in an answer, for everything rows are grouped by.
    groups: &'static [(&'static str, &'static str)],
    pub limitations: &'static [&'static str],
}

/// A question as it travels in an answer.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Described {
    pub recipe_id: String,
    pub title: String,
    pub dataset_id: String,
    pub source_url: String,
    pub version: String,
    pub dimensions: Vec<String>,
    pub numbers: Vec<String>,
    pub units: BTreeMap<String, String>,
    pub limitations: Vec<String>,
    pub status: String,
    pub years: Vec<i32>,
}

pub const RECIPES: [Recipe; 5] = [
    Recipe {
        id: "crop-supply",
        title: "Oferta agrícola · EVA",
        words: "cultivos agricultura agrícola producción cosecha siembra área café papa arroz",
        dataset: "uejq-wxrr",
        subject: Subject::Crops,
        groups: &[
            ("c_digo_del_cultivo", "crop_code"),
            ("cultivo", "crop"),
            ("estado_f_sico_del_cultivo", "physical_state"),
            ("ciclo_del_cultivo", "cycle"),
        ],
        limitations: &[
            "Producción reportada, no demanda ni ventas; no equivale a una predicción.",
            "No sumar estados físicos o ciclos distintos; se agrupa por año de referencia (a_o).",
            "Según la nota oficial de uejq-wxrr, para cultivos transitorios el área cosechada, \
             la producción y el rendimiento desde 2022 corresponden a cosechas efectivas de cada \
             periodo; antes de 2022 corresponden a las siembras del periodo.",
            "Ruptura metodológica en 2022: se retienen los valores, pero se omite la variación \
             2021-2022 para todos los ciclos sin una correspondencia documentada de sus códigos. \
             No se infiere una base de siembra o cosecha para los cultivos permanentes.",
            "Rendimiento = producción / área cosechada; denominador cero no es cero rendimiento.",
        ],
    },
    Recipe {
        id: "tourism-register",
        title: "Registros turísticos · RNT",
        words: "turismo hoteles alojamiento hospedaje agencias guías restaurantes registro nacional",
        dataset: "thwd-ivmp",
        subject: Subject::Tourism,
        groups: &[("categoria", "category"), ("estado_rnt", "registration_status")],
        limitations: &[
            "Año de registro, NO stock histórico de establecimientos activos ni demanda turística.",
            "Estado reportado en la consulta; las cohortes no miden aperturas ni ocupación.",
            "Un registro puede aparecer en grupos diferentes; no sumar grupos como total único.",
        ],
    },
    Recipe {
        id: "public-contracts",
        title: "Contratación pública · SECOP II",
        words: "contratos compras públicas estado secop entidades valor tipo",
        dataset: "jbjy-vk9h",
        subject: Subject::Contracts,
        groups: &[("tipo_de_contrato", "category")],
        limitations: &[
            "Valor registrado de contratos firmados, no ingresos del proveedor ni pagos efectivos.",
            "Departamento de la entidad compradora, no lugar de ejecución; etiqueta explícita.",
            "SECOP II no cubre toda la contratación; las revisiones pueden cambiar los valores.",
        ],
    },
    Recipe {
        id: "procurement-methods",
        title: "Cómo compra el Estado · SECOP II",
        words: "contratos compras públicas estado secop modalidad licitación mínima cuantía directa",
        dataset: "jbjy-vk9h",
        subject: Subject::Contracts,
        groups: &[("modalidad_de_contratacion", "procurement_method")],
        limitations: &[
            "Modalidad de contratos firmados; no licitaciones abiertas ni adjudicación futura.",
            "Contratación directa no equivale a irregularidad ni a un juicio de cumplimiento.",
            "Departamento del comprador, no lugar de ejecución; valores nominales, no pagos.",
        ],
    },
    Recipe {
        id: "procurement-sectors",
        title: "Sectores compradores · SECOP II",
        words: "contratos compras públicas estado secop sector educación salud defensa entidades",
        dataset: "jbjy-vk9h",
        subject: Subject::Contracts,
        groups: &[("sector", "buyer_sector")],
        limitations: &[
            "Sector del comprador; no CIIU del proveedor ni categoría del producto.",
            "No unir estos nombres con sectores DANE/CIIU sin correspondencia revisada.",
            "Departamento del comprador; contratos y valores nominales, no ventas ni pagos.",
        ],
    },
];

pub fn recipe(id: &str) -> Option<&'static Recipe> {
    RECIPES.iter().find(|recipe| recipe.id == id)
}

/// Name of a department in these tables and in saved answers.
pub fn department_name(place: &Place) -> &str {
    match place.code {
        "11" => "Bogotá",
        "88" => "San Andrés, Providencia y Santa Catalina",
        _ => &place.name,
    }
}

/// Everything that can be asked, as the published catalogue lists it.
pub fn catalog() -> Value {
    json!({
        "version": VERSION,
        "recipes": RECIPES.iter().map(Recipe::described).collect::<Vec<_>>(),
        "departments": places::departments()
            .map(|place| json!({"code": place.code, "name": department_name(place)}))
            .collect::<Vec<_>>(),
        "retention": {
            "cache_seconds": FRESH,
            "scratch_seconds": 0,
            "evidence": "immutable_aggregate_responses_and_results",
        },
        "not_implemented": [
            "arbitrary_question_execution",
            "unreviewed_identity_joins",
            "complete_compliance_clearance",
            "all_108_opportunities",
        ],
    })
}

impl Recipe {
    pub fn dimensions(&self) -> impl Iterator<Item = &'static str> {
        self.groups.iter().map(|(_, name)| *name)
    }

    fn units(&self) -> &'static [(&'static str, &'static str)] {
        match self.subject {
            Subject::Crops => &[
                ("records", "filas fuente"),
                ("production_tonnes", "toneladas"),
                ("harvested_hectares", "hectáreas"),
                ("yield_t_ha", "toneladas/hectárea"),
            ],
            Subject::Tourism => {
                &[("records", "filas fuente"), ("registrations", "RNT distintos dentro del grupo")]
            }
            Subject::Contracts => &[
                ("records", "filas fuente"),
                ("contracts", "contratos distintos dentro del grupo"),
                ("value_cop", "COP nominales; solo si no hay IDs duplicados"),
            ],
        }
    }

    pub fn unit(&self, number: &str) -> &'static str {
        self.units().iter().find(|(name, _)| *name == number).map_or("", |(_, unit)| *unit)
    }

    fn numbers(&self) -> &'static [&'static str] {
        match self.subject {
            Subject::Crops => &["records", "production_tonnes", "harvested_hectares"],
            Subject::Tourism => &["records", "registrations"],
            Subject::Contracts => &["records", "contracts", "value_cop"],
        }
    }

    /// The figure that tells the size of a group.
    pub fn metric(&self) -> &'static str {
        match self.subject {
            Subject::Crops => "production_tonnes",
            Subject::Tourism => "registrations",
            Subject::Contracts => "contracts",
        }
    }

    /// Counts that prove a sum used every row, with the sum each one vouches for.
    fn completeness(&self) -> &'static [(&'static str, &'static str)] {
        match self.subject {
            Subject::Crops => {
                &[("production_count", "production_tonnes"), ("area_count", "harvested_hectares")]
            }
            Subject::Tourism => &[],
            Subject::Contracts => &[("value_count", "value_cop")],
        }
    }

    pub fn source_url(&self) -> String {
        format!("https://www.datos.gov.co/d/{}", self.dataset)
    }

    pub fn described(&self) -> Described {
        let owned = |names: &[&str]| names.iter().map(ToString::to_string).collect();
        Described {
            recipe_id: self.id.into(),
            title: self.title.into(),
            dataset_id: self.dataset.into(),
            source_url: self.source_url(),
            version: VERSION.into(),
            dimensions: self.dimensions().map(Into::into).collect(),
            numbers: owned(self.numbers()),
            units: self
                .units()
                .iter()
                .map(|(name, unit)| (name.to_string(), unit.to_string()))
                .collect(),
            limitations: owned(self.limitations),
            status: "bounded_live_read".into(),
            years: YEARS.into(),
        }
    }

    /// The question for one year, grouped at the source so no row about a person is read.
    fn query(&self, place: &Place, year: i32) -> Select {
        let mut select = Select::from(self.dataset).limit(MAX_GROUPS as u32 + 1).fresh(FRESH);
        for (column, name) in self.groups {
            select = select.group_term(Term::Column((*column).into()), name).asc(column);
        }
        let filled = |column: &str| Term::CountFilled(column.into());
        let select = select.count("records");
        match self.subject {
            Subject::Crops => select
                .sum("producci_n", "production_tonnes")
                .sum("rea_cosechada", "harvested_hectares")
                .field(filled("producci_n"), "production_count")
                .field(filled("rea_cosechada"), "area_count")
                .filter(all([
                    eq("c_digo_dane_departamento", place.code),
                    eq("a_o", i64::from(year)),
                ])),
            Subject::Tourism => select
                .field(Term::CountDistinct("codigo_rnt".into()), "registrations")
                .filter(all([
                    eq("cod_dpto", place.code.parse::<i64>().unwrap_or_default()),
                    eq("ano", year.to_string()),
                ])),
            Subject::Contracts => select
                .field(Term::CountDistinct("id_contrato".into()), "contracts")
                .sum("valor_del_contrato", "value_cop")
                .field(filled("valor_del_contrato"), "value_count")
                .filter(all([
                    eq("departamento", buyer_department(place)),
                    gte("fecha_de_firma", first_day(year)),
                    lt("fecha_de_firma", first_day(year + 1)),
                ])),
        }
    }
}

/// How SECOP II writes the department of a buyer.
fn buyer_department(place: &Place) -> &str {
    if place.code == "11" { "Distrito Capital de Bogotá" } else { department_name(place) }
}

fn first_day(year: i32) -> NaiveDate {
    NaiveDate::from_ymd_opt(year, 1, 1).unwrap_or_default()
}
