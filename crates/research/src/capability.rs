//! What an investigation can do. The list is closed: a question never becomes an address, a query
//! or a source that nobody reviewed.

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_kit::choice;
use traza_net::{Access, Lake};
use traza_source::capability as source;
use traza_territory::{places, recipes};
use traza_web::App;

use crate::{
    observe::Kind,
    plan::{MAX_ROWS, MAX_STEPS, PLANNER},
    topic::TOPICS,
};

pub const VERSION: &str = "investigation-capabilities/1";

choice! {
    pub enum Capability {
        Directory = "company_directory_lookup" => "Buscar la empresa en los directorios públicos",
        Screening = "organization_screening" => "Buscar la empresa en las listas de sanciones y multas",
        Purchases = "procurement_stage_lookup" => "Buscar compras públicas en SECOP II",
        Sector = "decision_recipe_read" => "Consultar un sector en un departamento",
        Survey = "consumer_survey_brief" => "Leer lo que publicó el DANE sobre internet e inteligencia artificial",
        Comparison = "territory_comparison" => "Comparar dos departamentos",
    }
}

choice! {
    /// What somebody can ask for. Each sector question is asked for on its own.
    pub enum Want {
        Directory = "company_directory_lookup" => "Quién es la empresa",
        Screening = "organization_screening" => "Si está en listas de sanciones y multas",
        Purchases = "procurement_stage_lookup" => "Compras públicas",
        Methods = "decision:procurement-methods" => "Cómo contratan las entidades",
        Sectors = "decision:procurement-sectors" => "Qué sectores del Estado compran",
        Contracts = "decision:public-contracts" => "Qué tipos de contrato se firman",
        Crops = "decision:crop-supply" => "Cosechas",
        Tourism = "decision:tourism-register" => "Hoteles y otros prestadores de turismo",
        Survey = "consumer_survey_brief" => "Internet e inteligencia artificial",
        Comparison = "territory_comparison" => "Comparación entre departamentos",
    }
}

/// How much one step may read before it stops.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Limits {
    pub max_rows: usize,
    pub max_bytes: i64,
    pub timeout_seconds: i64,
    pub max_source_calls: i64,
    pub cost_units: i64,
}

impl Want {
    pub fn capability(self) -> Capability {
        match self {
            Self::Directory => Capability::Directory,
            Self::Screening => Capability::Screening,
            Self::Purchases => Capability::Purchases,
            Self::Survey => Capability::Survey,
            Self::Comparison => Capability::Comparison,
            Self::Methods | Self::Sectors | Self::Contracts | Self::Crops | Self::Tourism => {
                Capability::Sector
            }
        }
    }

    /// The reviewed question about a sector it stands for.
    pub fn recipe(self) -> Option<&'static str> {
        self.as_str().strip_prefix("decision:")
    }

    pub fn of_recipe(recipe: &str) -> Option<Self> {
        Self::parse(&format!("decision:{recipe}"))
    }
}

impl Capability {
    pub const fn about(self) -> &'static str {
        match self {
            Self::Directory => {
                "Empresas cuyo nombre o NIT coincide en el registro mercantil o en Supersociedades. Cuál de ellas es la que buscas lo decide una persona."
            }
            Self::Screening => {
                "Registros de listas oficiales de Colombia y de otros países que podrían ser la empresa. Cada uno lo revisa una persona."
            }
            Self::Purchases => {
                "Planes de compra, procesos y contratos que mencionan las palabras que escribiste, y contratos que firmó la empresa."
            }
            Self::Sector => {
                "Totales que publica una fuente oficial para un departamento y un año, con el año anterior al lado."
            }
            Self::Survey => {
                "Cifras de todo el país de la Encuesta de Calidad de Vida y de la encuesta de tecnología en los hogares."
            }
            Self::Comparison => {
                "Pone lado a lado lo que ya se leyó de cada departamento. No vuelve a consultar nada."
            }
        }
    }

    pub const fn limitations(self) -> &'static [&'static str] {
        match self {
            Self::Directory => &[
                "Aparecer en un directorio no prueba que la empresa siga activa ni que pueda cumplir.",
                "Traza no escoge por ti entre nombres parecidos.",
            ],
            Self::Screening => &[
                "No busca personas, procesos judiciales ni noticias.",
                "Que no aparezca no es una autorización.",
            ],
            Self::Purchases => &[
                "Busca las palabras tal como están escritas. No incluye productos parecidos ni dice si una oportunidad sigue abierta.",
                "No suma valores de planes, procesos y contratos.",
            ],
            Self::Sector => &[
                "Guarda los 50 grupos más grandes del año y avisa cuando había más.",
                "Que un grupo no aparezca no significa que su valor sea cero.",
            ],
            Self::Survey => &[
                "Son cifras de todo el país y no cambian con el departamento que elijas.",
                "Dicen qué parte de la gente lo hace. No son ventas ni demanda.",
            ],
            Self::Comparison => &[
                "Solo compara lo que aparece en los dos departamentos. No dice cuál es mejor.",
                "Lo que falta en uno queda sin comparar, no en cero.",
            ],
        }
    }

    pub fn sources(self) -> Vec<String> {
        let own = |ids: &[&str]| ids.iter().map(ToString::to_string).collect();
        match self {
            Self::Directory => own(&["company-directory"]),
            Self::Screening => {
                traza_market::lists::LISTS.iter().map(|list| list.id.to_owned()).collect()
            }
            Self::Purchases => {
                own(&["socrata:9sue-ezhx", "socrata:p6dx-8zbt", "socrata:jbjy-vk9h"])
            }
            Self::Sector => own(&["socrata:jbjy-vk9h", "socrata:uejq-wxrr", "socrata:thwd-ivmp"]),
            Self::Survey => own(&["dane-ecv", "dane-entic"]),
            Self::Comparison => own(&["investigation-observations"]),
        }
    }

    pub const fn kinds(self) -> &'static [Kind] {
        match self {
            Self::Directory => &[Kind::DirectorySearch, Kind::Candidate],
            Self::Screening => &[Kind::ListCheck, Kind::ListRecord],
            Self::Purchases => &[Kind::PurchaseSearch, Kind::Purchase],
            Self::Sector => &[Kind::SectorRead, Kind::Group],
            Self::Survey => &[Kind::Survey, Kind::Indicator],
            Self::Comparison => &[Kind::Comparison],
        }
    }

    pub const fn limits(self) -> Limits {
        const MIB: i64 = 1_048_576;
        let (rows, bytes, seconds, calls, cost) = match self {
            Self::Directory => (21, MIB, 30, 3, 1),
            Self::Screening => (102, 48 * MIB, 120, 6, 3),
            Self::Purchases => (51, 6 * MIB, 60, 6, 2),
            Self::Sector => (51, 4 * MIB, 50, 2, 2),
            Self::Survey => (21, MIB, 15, 0, 1),
            Self::Comparison => (50, 0, 10, 0, 1),
        };
        Limits {
            max_rows: rows,
            max_bytes: bytes,
            timeout_seconds: seconds,
            max_source_calls: calls,
            cost_units: cost,
        }
    }

    const fn processing(self) -> &'static str {
        match self {
            Self::Comparison => "deterministic_calculation",
            _ => "original_observation",
        }
    }

    /// The group of sources it stops with.
    pub const fn group(self) -> Option<&'static str> {
        match self {
            Self::Directory => Some(source::DIRECTORY),
            Self::Screening => Some(source::SCREENING),
            Self::Purchases => Some(source::BUYERS),
            Self::Sector => Some(source::DECISIONS),
            Self::Survey => Some(source::SURVEYS),
            Self::Comparison => None,
        }
    }

    /// Whether this installation can do it now: nobody paused its sources, and it either has the
    /// table or may ask the source for it.
    fn ready(self, app: &App) -> bool {
        let open = self.group().is_none_or(|group| source::require(app, group).is_ok());
        let lake = app.get::<Lake>();
        let live = lake.net().access() != Access::Off;
        let kept = |table: &str| matches!(lake.local(table), Ok(Some(_)));
        let answers = match self {
            Self::Directory => live || kept("c82u-588k") || kept("6cat-2gcs"),
            Self::Purchases => live || kept("jbjy-vk9h") || kept("p6dx-8zbt"),
            Self::Sector => live || kept("jbjy-vk9h") || kept("uejq-wxrr") || kept("thwd-ivmp"),
            // The lists say one by one which of them could not be read. The rest is always here.
            Self::Screening | Self::Survey | Self::Comparison => true,
        };
        open && answers
    }

    fn published(self) -> Value {
        json!({
            "capability_id": self,
            "version": VERSION,
            "title": self.label(),
            "description": self.about(),
            "source_ids": self.sources(),
            "processing": self.processing(),
            "observation_kinds": self.kinds(),
            "limits": self.limits(),
            "limitations": self.limitations(),
        })
    }
}

/// What this installation can answer now. A plan keeps the part it used.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Context {
    pub available: Vec<Capability>,
    /// Name of every department by its code.
    pub departments: BTreeMap<String, String>,
}

impl Context {
    pub fn now(app: &App) -> Self {
        let ready = Capability::ALL.iter().copied().filter(|capability| capability.ready(app));
        let mut available: Vec<Capability> = ready.collect();
        available.sort_by_key(|capability| capability.as_str());
        let departments = places::departments()
            .map(|place| (place.code.to_owned(), recipes::department_name(place).to_owned()));
        Self { available, departments: departments.collect() }
    }

    pub fn can(&self, capability: Capability) -> bool {
        self.available.contains(&capability)
    }
}

/// The only relation that may be drawn. A field of the source says it, so nobody infers it.
pub const BUYER_OF_RECORD: &str = "procurement_buyer_of_record";

/// Everything above as `investigations.capabilities` publishes it.
pub fn catalog(context: &Context) -> Value {
    json!({
        "planner_version": PLANNER,
        "capabilities": Capability::ALL.iter().map(|one| one.published()).collect::<Vec<_>>(),
        "context": context,
        "topics": TOPICS.iter().map(|topic| json!({
            "topic_id": topic.id,
            "label": topic.label,
            "pattern": topic.pattern,
            "capabilities": topic.wants,
            "reason": topic.reason,
        })).collect::<Vec<_>>(),
        "relation_types": [{
            "relation_type": BUYER_OF_RECORD,
            "label": "Entidad que compra",
            "review": "reviewed_source_field_binding",
            "contract": "docs/product/BUYER_DISCOVERY_CONTRACT.md",
            "meaning": "El registro público nombra a esta entidad como quien compra. No prueba que se haya adjudicado o pagado, ni que siga vigente.",
        }],
        "max_steps": MAX_STEPS,
        "max_observations": MAX_ROWS,
    })
}
