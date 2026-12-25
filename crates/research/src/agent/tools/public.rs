//! What the readers of investigations know: companies, lists, purchases, sectors and surveys.

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{buyer::Phase, folder::ProofKind};
use traza_kit::{Result, error::explain, nit};
use traza_territory::{
    places::{self, Level, Place},
    recipes::department_name,
};

use super::{Bench, Desk, Input, Output, refused};
use crate::{
    agent::desk::Found,
    capability::{Capability, Want},
    observe::Kind,
    plan::input::YEARS,
    run::turn::{Ending, Outcome},
    step::{self, Ask},
};

async fn ask(bench: &Bench, capability: Capability, parameters: Value) -> Result<Output> {
    let (app, actor) = (&bench.caller.app, &bench.caller.actor);
    let Outcome { state, error_code, observations, .. } =
        step::ask(app, actor, &Ask::new(capability, parameters)).await?;
    let why = error_code.as_deref().and_then(explain);
    if state == Ending::Failed {
        return Err(traza_kit::Error::unavailable(
            error_code.unwrap_or_else(|| "SOURCE_UNAVAILABLE".into()),
            why.unwrap_or("Esa fuente no respondió."),
        ));
    }
    let proof = |kind| match kind {
        Kind::SectorRead | Kind::Group | Kind::Survey | Kind::Indicator => ProofKind::Metric,
        _ => ProofKind::Revision,
    };
    let found = observations.into_iter().map(|draft| Found::new(proof(draft.kind), draft));
    Ok(Output {
        found: found.collect(),
        help: why.map(|why| format!("Falta algo: {why}\n")).unwrap_or_default(),
    })
}

/// The department that a name stands for.
fn department(name: &str) -> Result<&'static Place> {
    let place = places::named(Level::Department, name, None);
    place.or_else(|| places::get(name).filter(|place| place.level == Level::Department)).ok_or_else(
        || {
            refused(format!(
                "«{name}» no es un departamento de Colombia. Escribe su nombre completo."
            ))
        },
    )
}

fn year(year: i32) -> Result<i32> {
    if YEARS.contains(&year) {
        return Ok(year);
    }
    let years = YEARS.map(|year| year.to_string()).join(", ");
    Err(refused(format!("Solo se puede consultar uno de estos años: {years}.")))
}

/// A NIT without its check digit.
fn number(written: &str) -> Result<String> {
    let number = nit::parse(written).map(|nit| nit.base);
    number.ok_or_else(|| refused(format!("«{written}» no es un NIT.")))
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Company {
    /// Nombre o NIT de la empresa. Una sola empresa.
    empresa: String,
}

impl Input for Company {
    const ABOUT: &str = "Busca una empresa por su nombre o su NIT en los directorios públicos: \
        el registro mercantil, Supersociedades y SECOP II. Devuelve las que coinciden, con su NIT, \
        dónde están y en qué estado aparecen. Úsala primero cuando la pregunta nombre una empresa, \
        porque las demás herramientas necesitan su NIT. No busca personas.";

    fn said(&self) -> String {
        format!("Buscó la empresa «{}»", self.empresa)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        ask(bench, Capability::Directory, json!({ "query": self.empresa })).await
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Lists {
    /// Nombre de la empresa, tal como aparece en el directorio.
    nombre: String,
    /// Su NIT, si se conoce.
    nit: Option<String>,
}

impl Input for Lists {
    const ABOUT: &str = "Busca una empresa en las listas oficiales de sanciones y multas de \
        Colombia y de otros países. Devuelve cada lista con lo que dijo y los registros que \
        podrían ser la empresa. Un registro es una coincidencia que revisa una persona: no prueba \
        una sanción. Que no aparezca tampoco es una autorización. No busca personas.";

    fn said(&self) -> String {
        format!("Revisó las listas oficiales para «{}»", self.nombre)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let nit = self.nit.as_deref().map(number).transpose()?;
        let asked = match nit {
            Some(nit) => json!({ "name": self.nombre, "nit": nit }),
            None => json!({ "name": self.nombre }),
        };
        ask(bench, Capability::Screening, asked).await
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Contracts {
    /// NIT de la empresa que firmó los contratos.
    nit: String,
    /// Año de la firma: 2022, 2023, 2024 o 2025.
    anio: i32,
}

impl Input for Contracts {
    const ABOUT: &str = "Busca los contratos que una empresa firmó con el Estado en un año, según \
        SECOP II. Devuelve cada contrato con la entidad, el valor, el estado y las fechas. Sirve \
        para saber si una empresa le vende al Estado, a quién y por cuánto.";

    fn said(&self) -> String {
        format!("Buscó los contratos del NIT {} en {}", self.nit, self.anio)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let asked = json!({
            "stage": Phase::Contracts,
            "supplier": number(&self.nit)?,
            "year": year(self.anio)?,
        });
        ask(bench, Capability::Purchases, asked).await
    }
}

#[derive(Serialize, Deserialize, JsonSchema, Clone, Copy)]
#[serde(rename_all = "snake_case")]
enum Stage {
    Planes,
    Procesos,
    Contratos,
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Purchases {
    /// Planes de compra, procesos abiertos al público o contratos firmados.
    etapa: Stage,
    /// Una a tres palabras que deben estar en la descripción, como «aseo» o «equipos de cómputo».
    palabras: String,
    /// 2022, 2023, 2024 o 2025.
    anio: i32,
    /// Departamento de la entidad que compra, como «Antioquia». Sin él busca en todo el país.
    departamento: Option<String>,
}

impl Input for Purchases {
    const ABOUT: &str = "Busca compras públicas en SECOP II por las palabras de su descripción. \
        Devuelve hasta 50 registros con la entidad que compra, la descripción, el valor y las \
        fechas. Sirve para saber quién compra algo. Un valor de un plan, de un proceso y de un \
        contrato no son lo mismo y no se suman entre sí. Los planes no se filtran por departamento.";

    fn said(&self) -> String {
        let what = match self.etapa {
            Stage::Planes => "planes de compra",
            Stage::Procesos => "procesos",
            Stage::Contratos => "contratos",
        };
        let place =
            self.departamento.as_ref().map(|name| format!(" en {name}")).unwrap_or_default();
        format!("Buscó {what} con «{}»{place}, en {}", self.palabras, self.anio)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let term = self.palabras.trim();
        if !(3..=80).contains(&term.chars().count()) {
            return Err(refused("Las palabras deben tener entre 3 y 80 letras."));
        }
        let stage = match self.etapa {
            Stage::Planes => Phase::Plans,
            Stage::Procesos => Phase::Processes,
            Stage::Contratos => Phase::Contracts,
        };
        let mut asked = json!({ "stage": stage, "term": term, "year": year(self.anio)? });
        match self.departamento.as_deref().map(department).transpose()? {
            Some(_) if stage == Phase::Plans => {
                return Err(refused("Los planes de compra no se pueden buscar por departamento."));
            }
            Some(place) => {
                asked["department"] = place.code.into();
                asked["department_name"] = department_name(place).into();
            }
            None => {}
        }
        ask(bench, Capability::Purchases, asked).await
    }
}

#[derive(Serialize, Deserialize, JsonSchema, Clone, Copy)]
#[serde(rename_all = "snake_case")]
enum Topic {
    ComoContratan,
    SectoresQueCompran,
    TiposDeContrato,
    Cosechas,
    Turismo,
}

impl Topic {
    const fn want(self) -> Want {
        match self {
            Self::ComoContratan => Want::Methods,
            Self::SectoresQueCompran => Want::Sectors,
            Self::TiposDeContrato => Want::Contracts,
            Self::Cosechas => Want::Crops,
            Self::Turismo => Want::Tourism,
        }
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Sector {
    /// Cómo contratan las entidades, qué sectores del Estado compran, qué tipos de contrato se
    /// firman, qué se cosecha o cuántos hoteles y prestadores de turismo hay.
    tema: Topic,
    /// Nombre del departamento, como «Antioquia» o «Bogotá».
    departamento: String,
    /// 2022, 2023, 2024 o 2025.
    anio: i32,
}

impl Input for Sector {
    const ABOUT: &str = "Lee los totales que una fuente oficial publica para un departamento y un \
        año, con el año anterior al lado: contratación pública por modalidad, por sector y por \
        tipo de contrato, cosechas por cultivo y prestadores de turismo. Guarda los 50 grupos más \
        grandes. Para comparar departamentos, úsala una vez para cada uno.";

    fn said(&self) -> String {
        let what = traza_kit::text::small(self.tema.want().label());
        format!("Consultó {what} en {}, {}", self.departamento, self.anio)
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        let asked = json!({
            "recipe_id": self.tema.want().recipe(),
            "department": department(&self.departamento)?.code,
            "year": year(self.anio)?,
        });
        ask(bench, Capability::Sector, asked).await
    }
}

#[derive(Deserialize, JsonSchema)]
#[serde(deny_unknown_fields)]
pub(super) struct Surveys {}

impl Input for Surveys {
    const ABOUT: &str = "Lee lo que publicó el DANE sobre el uso de internet, de celulares y de \
        inteligencia artificial en los hogares del país. Son porcentajes nacionales. No cambian \
        por departamento y no son ventas ni demanda.";

    fn said(&self) -> String {
        "Leyó las encuestas del DANE sobre internet e inteligencia artificial".into()
    }

    async fn read(self, bench: &Bench, _: &Desk) -> Result<Output> {
        ask(bench, Capability::Survey, json!({})).await
    }
}
