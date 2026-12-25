//! What the assistant may read. The list is closed: every tool goes through a reader that Traza
//! already has, with the permissions of whoever asks, and none of them changes anything.

mod catalogue;
mod folder;
mod public;
mod sum;

use std::time::Instant;

use anthropic::types::beta::messages::BetaTool;
use schemars::JsonSchema;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::Value;
use traza_kit::{Error, Result, choice, digest, text::excerpt};
use traza_web::Caller;

use super::desk::{Desk, Found};
use crate::{
    capability::{Capability, Context},
    query::{self, tables},
};

choice! {
    pub enum Tool {
        Company = "buscar_empresa" => "Buscar una empresa",
        Lists = "revisar_listas" => "Revisar las listas oficiales",
        Contracts = "contratos_de_empresa" => "Buscar los contratos de una empresa",
        Purchases = "compras_publicas" => "Buscar compras públicas",
        Sector = "consultar_sector" => "Consultar un sector",
        Survey = "encuestas_dane" => "Leer las encuestas del DANE",
        Search = "buscar_fuentes" => "Buscar en el catálogo de fuentes",
        Tables = "tablas" => "Ver las tablas",
        Query = "consultar_sql" => "Consultar las tablas",
        Case = "leer_caso" => "Leer el caso",
        Pages = "buscar_en_documentos" => "Buscar en los documentos",
        Document = "leer_documento" => "Leer un documento",
        Sum = "calcular" => "Calcular",
    }
}

/// Who asks, and the only case that may be read to answer.
pub struct Bench {
    pub caller: Caller,
    pub case: Option<String>,
}

/// What a tool answers.
#[derive(Default)]
struct Output {
    found: Vec<Found>,
    /// Words that help to ask something else. Nobody can cite them.
    help: String,
}

impl From<Vec<Found>> for Output {
    fn from(found: Vec<Found>) -> Self {
        Self { found, help: String::new() }
    }
}

/// The input of a tool, which the model fills in.
trait Input: DeserializeOwned + JsonSchema + Send {
    /// What the tool does and when it is of use, for the model.
    const ABOUT: &str;

    /// What it does, for the person that asked.
    fn said(&self) -> String;

    fn read(self, bench: &Bench, desk: &Desk) -> impl Future<Output = Result<Output>> + Send;
}

/// What a tool was asked and how it went, for whoever wants to know where an answer comes from.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Receipt {
    pub tool: String,
    pub said: String,
    /// The question in SQL, when it made one.
    #[serde(default)]
    pub sql: Option<String>,
    pub records: usize,
    pub error: Option<String>,
    /// What the model was told when it failed.
    #[serde(default)]
    pub why: Option<String>,
    pub took_ms: u64,
    pub input_sha256: String,
    pub output_sha256: String,
}

/// What a call left to put on the desk.
pub struct Read {
    receipt: Receipt,
    output: Result<Output>,
}

/// What the model gets to know of a call.
pub struct Told {
    pub receipt: Receipt,
    pub text: String,
}

/// A call that nobody can make, whichever its reason.
fn refused(why: impl Into<String>) -> Error {
    Error::invalid("AGENT_TOOL_INPUT_INVALID", why.into())
}

fn definition<T: Input>(tool: Tool) -> BetaTool {
    BetaTool::strict_for_type::<T>(tool.as_str()).description(T::ABOUT)
}

impl Tool {
    fn definition(self) -> BetaTool {
        match self {
            Self::Company => definition::<public::Company>(self),
            Self::Lists => definition::<public::Lists>(self),
            Self::Contracts => definition::<public::Contracts>(self),
            Self::Purchases => definition::<public::Purchases>(self),
            Self::Sector => definition::<public::Sector>(self),
            Self::Survey => definition::<public::Surveys>(self),
            Self::Search => definition::<catalogue::Search>(self),
            Self::Tables => definition::<catalogue::Tables>(self),
            Self::Query => definition::<catalogue::Query>(self),
            Self::Case => definition::<folder::Case>(self),
            Self::Pages => definition::<folder::Pages>(self),
            Self::Document => definition::<folder::Document>(self),
            Self::Sum => definition::<sum::Sum>(self),
        }
    }

    async fn read(self, bench: &Bench, desk: &Desk, input: &Value) -> Read {
        match self {
            Self::Company => read::<public::Company>(self, bench, desk, input).await,
            Self::Lists => read::<public::Lists>(self, bench, desk, input).await,
            Self::Contracts => read::<public::Contracts>(self, bench, desk, input).await,
            Self::Purchases => read::<public::Purchases>(self, bench, desk, input).await,
            Self::Sector => read::<public::Sector>(self, bench, desk, input).await,
            Self::Survey => read::<public::Surveys>(self, bench, desk, input).await,
            Self::Search => read::<catalogue::Search>(self, bench, desk, input).await,
            Self::Tables => read::<catalogue::Tables>(self, bench, desk, input).await,
            Self::Query => read::<catalogue::Query>(self, bench, desk, input).await,
            Self::Case => read::<folder::Case>(self, bench, desk, input).await,
            Self::Pages => read::<folder::Pages>(self, bench, desk, input).await,
            Self::Document => read::<folder::Document>(self, bench, desk, input).await,
            Self::Sum => read::<sum::Sum>(self, bench, desk, input).await,
        }
    }
}

/// The tools that this question may use: what the person may see and this installation has.
pub fn offered(bench: &Bench) -> Result<Vec<Tool>> {
    let caller = &bench.caller;
    let context = Context::now(&caller.app);
    let public = caller.can("investigation:read");
    let reads = |capability| public && context.can(capability);
    let tables = caller.can(query::EXECUTE) && !tables::all(caller.get())?.is_empty();
    let open = |tool: &Tool| match tool {
        Tool::Company => reads(Capability::Directory),
        Tool::Lists => reads(Capability::Screening),
        Tool::Contracts | Tool::Purchases => reads(Capability::Purchases),
        Tool::Sector => reads(Capability::Sector),
        Tool::Survey => reads(Capability::Survey),
        Tool::Search => caller.can("search:read") && caller.can("catalog:read"),
        Tool::Tables | Tool::Query => tables,
        Tool::Case | Tool::Pages | Tool::Document => bench.case.is_some(),
        Tool::Sum => true,
    };
    Ok(Tool::ALL.iter().copied().filter(open).collect())
}

pub fn definitions(tools: &[Tool]) -> Vec<BetaTool> {
    tools.iter().map(|tool| tool.definition()).collect()
}

/// Makes one call of the model. One that fails says why in words that help to ask better.
pub async fn call(bench: &Bench, desk: &Desk, offered: &[Tool], name: &str, input: &Value) -> Read {
    match Tool::parse(name).filter(|tool| offered.contains(tool)) {
        Some(tool) => tool.read(bench, desk, input).await,
        None => {
            let error = refused(format!("No hay ninguna herramienta que se llame «{name}»."));
            Read { receipt: receipt(name, input, excerpt(name, 80)), output: Err(error) }
        }
    }
}

fn receipt(tool: &str, input: &Value, said: String) -> Receipt {
    Receipt {
        tool: excerpt(tool, 80),
        said,
        sql: None,
        records: 0,
        error: None,
        why: None,
        took_ms: 0,
        input_sha256: digest(input),
        output_sha256: String::new(),
    }
}

async fn read<T: Input>(tool: Tool, bench: &Bench, desk: &Desk, input: &Value) -> Read {
    let began = Instant::now();
    let mut receipt = receipt(tool.as_str(), input, tool.label().into());
    let output = match serde_json::from_value::<T>(input.clone()) {
        Ok(asked) => {
            receipt.said = excerpt(&asked.said(), 300);
            asked.read(bench, desk).await
        }
        Err(error) => Err(refused(format!("Esos datos no sirven para esta herramienta: {error}"))),
    };
    if tool == Tool::Query {
        receipt.sql = input["sql"].as_str().map(str::to_owned);
    }
    receipt.took_ms = began.elapsed().as_millis().try_into().unwrap_or(u64::MAX);
    Read { receipt, output }
}

impl Read {
    /// A call that was not made.
    pub fn skipped(name: &str, input: &Value, why: Error) -> Self {
        let said = Tool::parse(name).map_or_else(|| excerpt(name, 80), |tool| tool.label().into());
        Self { receipt: receipt(name, input, said), output: Err(why) }
    }

    /// The files that the call opened.
    pub fn files(&self) -> Vec<String> {
        let found = self.output.iter().flat_map(|output| &output.found);
        let mut files: Vec<String> = found.filter_map(|one| one.document_id.clone()).collect();
        files.sort_unstable();
        files.dedup();
        files
    }

    /// Puts on the desk what the call found, and tells the model about it.
    pub fn tell(self, desk: &mut Desk) -> Told {
        let Self { mut receipt, output } = self;
        let told = output.and_then(|output| {
            let nothing = output.found.is_empty() && output.help.is_empty();
            let shown = desk.put(output.found)?;
            receipt.records = shown.records;
            let help = if nothing { "No encontró nada." } else { &output.help };
            Ok(format!("{}{help}", shown.text))
        });
        let text = told.unwrap_or_else(|error| {
            receipt.error = Some(error.code().to_owned());
            receipt.why = Some(excerpt(error.message(), 300));
            error.message().to_owned()
        });
        receipt.output_sha256 = digest(&text);
        Told { receipt, text }
    }
}

impl Receipt {
    pub const fn failed(&self) -> bool {
        self.error.is_some()
    }
}
