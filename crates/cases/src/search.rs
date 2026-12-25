//! One search over everything Traza knows, answered by kind for other programs.
//!
//! Each kind is read on its own, with its own permission and time limit. A kind that could not
//! be read says so, because an empty list would look like a search without matches. People use
//! the search box instead, in `ui/search.rs`.

use std::time::Duration;

use futures::future::join_all;
use serde::Serialize;
use serde_json::Value;
use traza_kit::{At, Error, Identifier, Kind, Result, Str, choice, nit, text::words};
use traza_web::Caller;

use crate::{
    Cases, Found,
    library::{self, LibraryFilters, Shelf},
};

/// Results of each kind in one answer.
const EACH: usize = 5;

/// The kinds of result.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Topic {
    Companies,
    Territories,
    Questions,
    Cases,
    Sources,
}

/// Each kind with its name, the permission it needs and the seconds it may take, in the order
/// that other programs expect.
const TOPICS: [(Topic, &str, &str, u64); 5] = [
    (Topic::Companies, "companies", "entity:read", 4),
    (Topic::Territories, "territories", "geography:read", 2),
    (Topic::Questions, "questions", "search:read", 2),
    (Topic::Cases, "cases", "case:read", 3),
    (Topic::Sources, "sources", "catalog:read", 3),
];

/// What one slice found, best first.
#[derive(Debug, Clone)]
pub struct Matches<T> {
    pub items: Vec<T>,
    /// There are more than these.
    pub truncated: bool,
    /// One of the places it looks in did not answer.
    pub partial: bool,
}

/// A list that may have one more than what was asked for, which is how it says there are more.
impl<T> From<Vec<T>> for Matches<T> {
    fn from(items: Vec<T>) -> Self {
        Self { items, truncated: false, partial: false }
    }
}

choice! {
    /// Why a company answers a search.
    pub enum Likeness {
        Number = "exact_nit" => "Mismo NIT",
        Name = "exact_name" => "Mismo nombre",
        Start = "token_prefix" => "El nombre empieza igual",
        Typo = "typo_suggestion" => "Nombre parecido",
    }
}

/// A company as a directory describes it. It is not a confirmed identity.
#[derive(Debug, Clone, Serialize)]
pub struct CompanyHit {
    candidate_id: Identifier,
    name: Str<1, 500>,
    identifier_masked: String,
    source_ids: Vec<Str<1, 120>>,
    match_method: Likeness,
    identity_status: &'static str,
}

impl CompanyHit {
    /// Only the last three digits of the number leave Traza this way.
    pub fn new<'a>(
        candidate: Identifier,
        name: &str,
        number: &str,
        sources: impl IntoIterator<Item = &'a str>,
        likeness: Likeness,
    ) -> Self {
        let base = nit::parse(number).map_or_else(|| number.to_owned(), |nit| nit.base);
        let digits: Vec<char> = base.chars().filter(char::is_ascii_digit).collect();
        let last: String = digits[digits.len().saturating_sub(3)..].iter().collect();
        Self {
            candidate_id: candidate,
            name: Str::clip(name),
            identifier_masked: format!("******{last:0>3}"),
            source_ids: sources.into_iter().take(10).map(Str::clip).collect(),
            match_method: likeness,
            identity_status: "source_observation_not_canonical",
        }
    }
}

/// A department or a municipality of the official list.
#[derive(Debug, Clone, Serialize)]
pub struct TerritoryHit {
    geography_id: Str<1, 256>,
    geography_version_id: Str<1, 256>,
    scheme: &'static str,
    level: &'static str,
    code: Str<2, 5>,
    name: Str<1, 300>,
    parent_geography_id: Option<Str<1, 256>>,
}

impl TerritoryHit {
    /// `code` has two digits for a department and five for a municipality.
    pub fn new(id: &str, version: &str, code: &str, name: &str, parent: Option<&str>) -> Self {
        Self {
            geography_id: Str::clip(id),
            geography_version_id: Str::clip(version),
            scheme: "DIVIPOLA",
            level: if code.len() == 2 { "department" } else { "municipality" },
            code: Str::clip(code),
            name: Str::clip(name),
            parent_geography_id: parent.map(Str::clip),
        }
    }
}

/// Something Traza can answer. It describes the way to the answer, never the answer.
#[derive(Debug, Clone, Serialize)]
pub struct QuestionHit {
    capability_id: String,
    title: Str<1, 300>,
    answers: Str<0, 500>,
    limitation: Str<0, 500>,
    route: &'static str,
    kind: &'static str,
}

impl QuestionHit {
    /// A reviewed question about departments and years.
    pub fn recipe(id: &str, title: &str, limitation: &str) -> Self {
        Self {
            capability_id: format!("decision.{id}"),
            title: Str::clip(title),
            answers: Str::clip("Agregados publicados por departamento y año, con recibos."),
            limitation: Str::clip(limitation),
            route: "/investigations",
            kind: "reviewed_recipe",
        }
    }
}

/// Something the State publishes.
#[derive(Debug, Clone, Serialize)]
pub struct SourceHit {
    pub asset_id: Str<1, 256>,
    pub title: Str<1, 500>,
    pub resource_kind: Str<0, 120>,
    pub source_system_id: Str<0, 160>,
    pub publisher_name: Option<Str<0, 500>>,
    pub status: Str<0, 80>,
    pub access_class: Str<0, 80>,
}

#[derive(Debug, Serialize)]
struct CaseHit {
    case_id: String,
    title: String,
    kind: Shelf,
    status: &'static str,
    revision: Option<i64>,
    owner: Option<String>,
    updated_at: At,
}

struct Capability {
    id: &'static str,
    title: &'static str,
    answers: &'static str,
    limitation: &'static str,
    route: &'static str,
    kind: &'static str,
    /// Words people use when they look for it.
    words: &'static str,
}

const CAPABILITIES: [Capability; 7] = [
    Capability {
        id: "customers.public_buyers",
        title: "Encontrar compradores públicos",
        answers: "Planes, procesos y contratos publicados en SECOP II para una frase literal, año y etapa.",
        limitation: "Una coincidencia textual no prueba ajuste del producto ni un proceso abierto.",
        route: "/customers",
        kind: "workflow",
        words: "clientes compradores secop licitaciones contratos procesos planes compras \
            publicas entidades estatales vender ventas oportunidad",
    },
    Capability {
        id: "suppliers.directory",
        title: "Buscar proveedores por razón social o NIT",
        answers: "Observaciones de registro corporativo con su identidad fuente y cobertura.",
        limitation: "El directorio no acredita productos, capacidad, certificados ni cotizaciones.",
        route: "/suppliers",
        kind: "workflow",
        words: "proveedores empresas nit razon social abastecimiento compras cotizaciones \
            lista corta comparar",
    },
    Capability {
        id: "relationship.review",
        title: "Revisar una relación con una organización",
        answers: "Verificaciones por fuente, identidad seleccionada y decisión responsable del caso.",
        limitation: "La falta de evidencia nunca se convierte en aprobación ni en ausencia de hallazgos.",
        route: "/screening",
        kind: "workflow",
        words: "revisar revision relacion contraparte debida diligencia screening sanciones ofac \
            onu listas cumplimiento kyb riesgo organizacion",
    },
    Capability {
        id: "markets.territory",
        title: "Perfil territorial por departamento o municipio",
        answers: "Contexto económico, demográfico y laboral oficial con base geográfica DIVIPOLA.",
        limitation: "Es contexto territorial; no mide ventas ni demanda de un producto.",
        route: "/markets",
        kind: "workflow",
        words: "territorio territorial mercados departamento municipio poblacion pib economia \
            dane divipola region empleo",
    },
    Capability {
        id: "markets.surveys",
        title: "Encuestas publicadas de consumo y hogares",
        answers: "Celdas publicadas de gasto, cultura, lectura, uso del tiempo y tecnología.",
        limitation: "Solo estimaciones publicadas y revisadas, con su denominador original.",
        route: "/markets",
        kind: "workflow",
        words: "encuestas consumo consumidor hogares gasto cultura lectura tiempo tic tecnologia \
            audiencia enph ecv",
    },
    Capability {
        id: "scenarios.templates",
        title: "Escenarios con supuestos explícitos",
        answers: "Pintura, lavandería y costo entregado a partir de entradas con unidad y origen.",
        limitation: "Un escenario no es demanda observada ni un pronóstico validado.",
        route: "/scenarios",
        kind: "scenario_template",
        words: "escenarios supuestos pintura lavanderia costo entregado flete simulacion estimar \
            calcular",
    },
    Capability {
        id: "investigations.plan",
        title: "Preparar una investigación acotada",
        answers: "Un plan con preguntas soportadas y fuentes candidatas para revisar.",
        limitation: "Preparar el plan no responde la pregunta; la respuesta sale al ejecutarlo con sus fuentes.",
        route: "/investigations",
        kind: "workflow",
        words: "investigar investigaciones preguntas fuentes plan analisis",
    },
];

impl From<&Capability> for QuestionHit {
    fn from(known: &Capability) -> Self {
        Self {
            capability_id: known.id.into(),
            title: Str::clip(known.title),
            answers: Str::clip(known.answers),
            limitation: Str::clip(known.limitation),
            route: known.route,
            kind: known.kind,
        }
    }
}

/// Whether every word someone typed starts a word of a text.
pub(crate) fn speaks_of(text: &str, asked: &str) -> bool {
    let (known, asked) = (words(text), words(asked));
    !asked.is_empty() && asked.iter().all(|word| known.iter().any(|known| known.starts_with(word)))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
enum Status {
    Ok,
    Unavailable,
    NotAuthorized,
    NotConfigured,
    QueryTooShort,
}

/// How one kind answered.
struct Answer {
    status: Status,
    code: Option<String>,
    items: Vec<Value>,
    truncated: bool,
    partial: bool,
}

impl Answer {
    fn without(status: Status, code: &str) -> Self {
        let (items, code) = (Vec::new(), Some(code.to_owned()));
        Self { status, code, items, truncated: false, partial: false }
    }

    fn with<T: Serialize>(found: Matches<T>) -> Result<Self> {
        let truncated = found.truncated || found.items.len() > EACH;
        let items = found.items.iter().take(EACH).map(serde_json::to_value);
        let items = items.collect::<serde_json::Result<_>>()?;
        Ok(Self { status: Status::Ok, code: None, items, truncated, partial: found.partial })
    }

    /// What a slice says through its hook, if there is one.
    async fn asked<T: Serialize>(answer: Found<'_, Matches<T>>, missing: &str) -> Result<Self> {
        match answer {
            None => Ok(Self::without(Status::NotConfigured, missing)),
            Some(found) => Self::with(found.await?),
        }
    }

    fn refused(kind: &str, error: &Error) -> Self {
        match error.kind() {
            Kind::Forbidden | Kind::Unauthorized => {
                Self::without(Status::NotAuthorized, "SEARCH_GROUP_NOT_AUTHORIZED")
            }
            Kind::Internal => {
                tracing::error!(kind, %error, "search failed for one kind");
                Self::without(Status::Unavailable, "SEARCH_GROUP_FAILED")
            }
            _ => Self::without(Status::Unavailable, error.code()),
        }
    }
}

#[derive(Serialize)]
struct Group {
    kind: &'static str,
    status: Status,
    limit: usize,
    truncated: bool,
    /// Only companies come from several directories.
    #[serde(skip_serializing_if = "Option::is_none")]
    partial: Option<bool>,
    /// Why there is no answer. Empty when there is one, even without matches.
    safe_code: Option<String>,
    items: Vec<Value>,
}

impl Group {
    fn new(kind: &'static str, answer: Answer) -> Self {
        Self {
            kind,
            status: answer.status,
            limit: EACH,
            truncated: answer.truncated,
            partial: (kind == "companies").then_some(answer.partial),
            safe_code: answer.code,
            items: answer.items,
        }
    }
}

#[derive(Serialize)]
pub struct Search {
    schema_version: &'static str,
    query: Str<2, 120>,
    scope: &'static str,
    groups: Vec<Group>,
    deadline_ms: u64,
}

/// Looks for a text in every kind at once. Without `private` the cases stay out, whoever asks.
pub async fn search(caller: &Caller, query: Str<2, 120>, private: bool) -> Search {
    let topics = TOPICS.iter().filter(|(topic, ..)| private || *topic != Topic::Cases);
    let work = topics.map(|(topic, kind, permission, seconds)| {
        let (caller, query) = (caller.clone(), query.to_string());
        async move {
            let answer = if caller.can(permission) {
                read(*topic, kind, Duration::from_secs(*seconds), caller, query).await
            } else {
                Answer::without(Status::NotAuthorized, "SEARCH_GROUP_NOT_AUTHORIZED")
            };
            Group::new(kind, answer)
        }
    });
    Search {
        schema_version: "workspace-search/1",
        scope: if private { "private" } else { "public" },
        groups: join_all(work).await,
        deadline_ms: TOPICS.iter().map(|(.., seconds)| seconds * 1000).max().unwrap_or_default(),
        query,
    }
}

/// Reads one kind apart from the others. A late one finishes on its own and nobody waits for it.
async fn read(
    topic: Topic,
    kind: &str,
    patience: Duration,
    caller: Caller,
    query: String,
) -> Answer {
    let work = tokio::spawn(async move {
        match topic {
            Topic::Companies => companies(&caller, &query).await,
            Topic::Territories => territories(&caller, &query).await,
            Topic::Questions => questions(&caller, &query).await,
            Topic::Cases => cases(&caller, &query),
            Topic::Sources => sources(&caller, &query).await,
        }
    });
    match tokio::time::timeout(patience, work).await {
        Ok(Ok(Ok(answer))) => answer,
        Ok(Ok(Err(error))) => Answer::refused(kind, &error),
        Ok(Err(_)) => Answer::without(Status::Unavailable, "SEARCH_GROUP_FAILED"),
        Err(_) => Answer::without(Status::Unavailable, "SEARCH_GROUP_DEADLINE"),
    }
}

async fn companies(caller: &Caller, query: &str) -> Result<Answer> {
    let hooks = &caller.get::<Cases>().hooks;
    let asked = hooks.iter().find_map(|hook| hook.search_companies(caller, query, EACH + 1));
    if asked.is_some() && query.chars().count() < 3 {
        return Ok(Answer::without(Status::QueryTooShort, "SEARCH_QUERY_TOO_SHORT"));
    }
    Answer::asked(asked, "COMPANY_DIRECTORY_DISABLED").await
}

async fn territories(caller: &Caller, query: &str) -> Result<Answer> {
    let hooks = &caller.get::<Cases>().hooks;
    let asked = hooks.iter().find_map(|hook| hook.search_territories(caller, query, EACH + 1));
    Answer::asked(asked, "SEARCH_GROUP_NOT_CONFIGURED").await
}

async fn sources(caller: &Caller, query: &str) -> Result<Answer> {
    let hooks = &caller.get::<Cases>().hooks;
    let asked = hooks.iter().find_map(|hook| hook.search_sources(caller, query, EACH + 1));
    Answer::asked(asked, "SEARCH_GROUP_NOT_CONFIGURED").await
}

/// The questions everyone has, and then the ones that other slices add.
async fn questions(caller: &Caller, query: &str) -> Result<Answer> {
    let known = CAPABILITIES
        .iter()
        .filter(|known| speaks_of(&[known.title, known.answers, known.words].join(" "), query));
    let mut found = Matches::from(known.map(QuestionHit::from).collect::<Vec<_>>());
    for hook in &caller.get::<Cases>().hooks {
        if let Some(more) = hook.search_questions(caller, query, EACH + 1) {
            let more = more.await?;
            found.truncated |= more.truncated;
            found.items.extend(more.items);
        }
    }
    Answer::with(found)
}

fn cases(caller: &Caller, query: &str) -> Result<Answer> {
    if caller.viewer.tenant.is_none() {
        return Ok(Answer::without(Status::NotAuthorized, "TENANT_CONTEXT_REQUIRED"));
    }
    let filters = LibraryFilters { query: Str::clip(query), ..LibraryFilters::default() };
    let page = caller.read(|tx| library::list(tx, caller.get::<Cases>(), &filters, None, EACH))?;
    let items = page.items.into_iter().map(|item| CaseHit {
        case_id: item.case_id,
        title: item.title,
        kind: item.kind,
        status: item.status,
        revision: item.revision,
        owner: item.owner,
        updated_at: item.updated_at,
    });
    let truncated = page.next_cursor.is_some();
    Answer::with(Matches { items: items.collect(), truncated, partial: false })
}
