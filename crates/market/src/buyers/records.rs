//! Published records of the three phases of a public purchase: plans, processes and contracts.
//!
//! Each phase is a table of its own. They are never joined or added, because nothing in the
//! source says that a plan became a process or a process a contract.

use chrono::NaiveDate;
use traza_cases::buyer::{BuyerScope, Observation, Order, Phase, Snapshot};
use traza_kit::{At, Error, Result, digest};
use traza_net::{
    Rec, Rows, Select,
    lake::{Term, eq, gte, has, lt, one_of},
};

use crate::{
    places,
    portal::{self, FRESH, Publication},
};

/// Column and published type of a field.
type Source = (&'static str, &'static str);

/// Where each field of a record comes from.
pub struct Fields {
    record_id: Source,
    buyer_name: Source,
    buyer_identifier: Source,
    buyer_department: Option<Source>,
    buyer_city: Option<Source>,
    pub description: Source,
    pub classification: Source,
    source_status: Option<Source>,
    pub reference_date: Source,
    pub end_date: Source,
    source_url: Source,
    /// Column that places a record in a year.
    pub year: Source,
}

const PLANS: Fields = Fields {
    record_id: ("identificador_unico", "text"),
    buyer_name: ("nombre_entidad", "text"),
    buyer_identifier: ("nit_entidad", "text"),
    buyer_department: None,
    buyer_city: None,
    description: ("descripcion", "text"),
    classification: ("categorias_unspsc", "text"),
    source_status: None,
    reference_date: ("fecha_esperada_de_inicio", "text"),
    end_date: ("fecha_esperada_de_recepcion", "text"),
    source_url: ("url_proceso", "url"),
    year: ("annio", "number"),
};

const PROCESSES: Fields = Fields {
    record_id: ("id_del_proceso", "text"),
    buyer_name: ("entidad", "text"),
    buyer_identifier: ("nit_entidad", "text"),
    buyer_department: Some(("departamento_entidad", "text")),
    buyer_city: Some(("ciudad_entidad", "text")),
    description: ("descripci_n_del_procedimiento", "text"),
    classification: ("codigo_principal_de_categoria", "text"),
    source_status: Some(("estado_del_procedimiento", "text")),
    reference_date: ("fecha_de_publicacion_del", "calendar_date"),
    end_date: ("fecha_de_recepcion_de", "calendar_date"),
    source_url: ("urlproceso", "url"),
    year: ("fecha_de_publicacion_del", "calendar_date"),
};

const CONTRACTS: Fields = Fields {
    record_id: ("id_contrato", "text"),
    buyer_name: ("nombre_entidad", "text"),
    buyer_identifier: ("nit_entidad", "number"),
    buyer_department: Some(("departamento", "text")),
    buyer_city: Some(("ciudad", "text")),
    description: ("descripcion_del_proceso", "text"),
    classification: ("codigo_de_categoria_principal", "text"),
    source_status: Some(("estado_contrato", "text")),
    reference_date: ("fecha_de_firma", "calendar_date"),
    end_date: ("fecha_de_fin_del_contrato", "calendar_date"),
    source_url: ("urlproceso", "url"),
    year: ("fecha_de_firma", "calendar_date"),
};

pub const fn fields(phase: Phase) -> &'static Fields {
    match phase {
        Phase::Plans => &PLANS,
        Phase::Processes => &PROCESSES,
        Phase::Contracts => &CONTRACTS,
    }
}

impl Fields {
    /// Contract field and source, in the order in which the digest of the shape lists them.
    fn listed(&self) -> Vec<(&'static str, Source)> {
        let maybe = [
            ("buyer_department", self.buyer_department),
            ("buyer_city", self.buyer_city),
            ("source_status", self.source_status),
        ];
        let mut out = vec![
            ("record_id", self.record_id),
            ("buyer_name", self.buyer_name),
            ("buyer_identifier", self.buyer_identifier),
            ("description", self.description),
            ("classification", self.classification),
            ("reference_date", self.reference_date),
            ("end_date", self.end_date),
            ("source_url", self.source_url),
        ];
        out.extend(maybe.into_iter().filter_map(|(name, source)| Some((name, source?))));
        out
    }

    /// Checks that the table still has the columns this reading was written for.
    pub fn verify(&self, publication: &Publication) -> Result<()> {
        let mut wanted: Vec<Source> =
            self.listed().into_iter().map(|(_, source)| source).chain([self.year]).collect();
        wanted.sort_unstable();
        let same = |(column, kind): &Source| match publication.columns.get(*column) {
            Some(found) if *kind == "url" => found == "url" || found == "text",
            Some(found) => found == kind,
            None => false,
        };
        match wanted.iter().find(|source| !same(source)) {
            Some((column, _)) => Err(Error::unavailable(
                "BUYER_SCHEMA_CHANGED",
                "SECOP II cambió la forma de sus datos. Traza no los lee hasta revisarla.",
            )
            .with("column", *column)),
            None => Ok(()),
        }
    }

    /// Digest of the columns and types a reading relies on.
    pub fn shape(&self) -> String {
        let kinds: serde_json::Map<String, serde_json::Value> = self
            .listed()
            .into_iter()
            .chain([("year", self.year)])
            .map(|(_, (column, kind))| (column.to_owned(), kind.into()))
            .collect();
        digest(&kinds)
    }

    /// The row of a page, which carries the published column names, as a record.
    pub fn observe(&self, phase: Phase, row: &Rec) -> Result<Observation> {
        let mut named = serde_json::Map::new();
        let id = row.raw(":id").or_else(|| row.raw(self.record_id.0));
        let listed = self.listed().into_iter().map(|(name, (column, _))| (name, row.raw(column)));
        for (name, value) in listed.chain([("source_row_id", id)]) {
            if let Some(value) = value {
                named.insert(name.into(), value.clone());
            }
        }
        Ok(observation(phase.dataset(), &Rec::new(named))?.0)
    }

    /// Every field under its contract name.
    pub fn select(&self, phase: Phase, publication: &Publication) -> Select {
        let row = if publication.has(":id") { ":id" } else { self.record_id.0 };
        let select = Select::from(phase.dataset())
            .field(Term::Column(row.into()), "source_row_id")
            .fresh(FRESH);
        self.listed().into_iter().fold(select, |select, (name, (column, _))| {
            select.field(Term::Column(column.into()), name)
        })
    }
}

/// The question a search asks its table. One row more than the limit tells whether there is
/// more.
pub fn question(scope: &BuyerScope, publication: &Publication) -> Select {
    let fields = fields(scope.stage);
    let (year, kind) = fields.year;
    let limit = u32::from(scope.limit);
    let page = u32::from(scope.page.unwrap_or(1));
    let mut select =
        fields.select(scope.stage, publication).filter(has(fields.description.0, &scope.term));
    select = if kind == "number" {
        select.filter(eq(year, i64::from(scope.year)))
    } else {
        let first = |year| NaiveDate::from_ymd_opt(year, 1, 1).unwrap_or_default();
        select.filter(gte(year, first(scope.year))).filter(lt(year, first(scope.year + 1)))
    };
    let place =
        fields.buyer_department.zip(scope.department.as_deref().and_then(places::published));
    if let Some(((column, _), names)) = place {
        select = select.filter(one_of(column, names));
    }
    if let (Some(start), Some(end)) = (scope.window_start, scope.window_end()) {
        select = select.filter(gte(fields.end_date.0, start)).filter(lt(fields.end_date.0, end));
    }
    let select = match scope.order {
        Some(Order::Upcoming) => select.asc("end_date").asc("source_row_id"),
        Some(Order::Recent) => select.desc("reference_date").asc("source_row_id"),
        None => select.asc("source_row_id"),
    };
    select.limit(limit + 1).offset((page - 1) * limit)
}

/// One record, exactly as published. The second value tells whether its link was left out
/// because it does not lead to an official site.
pub fn observation(dataset: &str, row: &Rec) -> Result<(Observation, bool)> {
    let text = |name: &str, max: usize| {
        row.text(name).map(|text| text.chars().take(max).collect::<String>())
    };
    let need = |name: &str, max: usize| {
        text(name, max).ok_or_else(|| {
            Error::unavailable(
                "BUYER_REQUIRED_FIELD_MISSING",
                "SECOP II publicó un registro sin sus datos básicos.",
            )
            .with("field", name)
        })
    };
    let source_row_id = need("source_row_id", 150)?;
    let link = text("source_url", 2000);
    let source_url = link.clone().filter(|link| Observation::official_url(link));
    let unsafe_link = link.is_some() && source_url.is_none();
    let observation = Observation {
        observation_id: Observation::id(dataset, &source_row_id),
        source_row_id,
        record_id: need("record_id", 300)?,
        buyer_name: need("buyer_name", 500)?,
        buyer_identifier: text("buyer_identifier", 500),
        buyer_department: text("buyer_department", 500),
        buyer_city: text("buyer_city", 500),
        description: need("description", 12_000)?,
        classification: text("classification", 4000),
        source_status: text("source_status", 500),
        reference_date: text("reference_date", 500),
        end_date: text("end_date", 500),
        source_url,
    };
    Ok((observation, unsafe_link))
}

/// Seals the rows of an answer with the question that produced them.
pub fn seal(
    scope: BuyerScope,
    publication: &Publication,
    select: &Select,
    answer: &Rows,
) -> Result<Snapshot> {
    let limit = usize::from(scope.limit);
    let mut rows = Vec::new();
    let mut unsafe_links = false;
    for row in answer.rows.iter().take(limit) {
        let (observation, dropped) = observation(scope.stage.dataset(), row)?;
        unsafe_links |= dropped;
        rows.push(observation);
    }
    let seal = Sealing {
        query_sha256: digest(&select.soql()),
        observed_at: answer.evidence.fetched_at,
        truncated: answer.rows.len() > limit,
        unsafe_links,
        extra: Vec::new(),
    };
    seal.close(scope, publication, rows)
}

/// What a snapshot says besides its rows.
pub struct Sealing {
    pub query_sha256: String,
    /// When the rows were read at the source, or when the stored table was downloaded.
    pub observed_at: At,
    pub truncated: bool,
    pub unsafe_links: bool,
    /// Conditions of the search that the published scope has no field for.
    pub extra: Vec<String>,
}

impl Sealing {
    pub fn close(
        self,
        scope: BuyerScope,
        publication: &Publication,
        rows: Vec<Observation>,
    ) -> Result<Snapshot> {
        let stage = scope.stage;
        let mut limitations = limitations(&scope);
        if publication.sample {
            limitations.push("Son datos de ejemplo, inventados.".into());
        }
        limitations.extend(self.extra);
        if self.unsafe_links {
            limitations.push(
                "Enlace fuente inseguro o inválido omitido; no se ejecutó ni se abrió.".into(),
            );
        }
        if self.truncated {
            limitations.push(
                "Hay más coincidencias; el registro centinela no se muestra ni se suma.".into(),
            );
        }
        Snapshot {
            schema_version: "buyer-discovery/1".into(),
            snapshot_id: String::new(),
            dataset_id: stage.dataset().into(),
            source_url: portal::page(stage.dataset()),
            source_revision: publication.revision.clone(),
            date_basis: stage.date_basis().into(),
            geography_basis: stage.geography_basis().into(),
            observed_at: self.observed_at.to_string(),
            query_sha256: self.query_sha256,
            schema_sha256: fields(stage).shape(),
            projection_sha256: String::new(),
            returned_count: rows.len(),
            truncated: self.truncated,
            limitations,
            rows,
            scope,
        }
        .seal()
    }
}

fn limitations(scope: &BuyerScope) -> Vec<String> {
    let mut out: Vec<String> = [
        "Coincidencia literal en la descripción; capacidad y ajuste a especificaciones no verificados.",
        "Resultado acotado de una publicación SECOP II, no total nacional ni ausencia de demanda.",
        "Identificadores de fila y registro conservados; sin unión entre planes, procesos y contratos.",
        "El estado publicado no demuestra que una oportunidad esté abierta ni autoriza participar.",
        "No selecciona campos de importes, proveedores, contactos ni pagos; texto literal de la fuente.",
    ]
    .map(str::to_owned)
    .into();
    match scope.stage {
        Phase::Plans => out.extend(
            [
                "Año de planeación; fechas previstas como texto publicado, no fechas garantizadas.",
                "Sin departamento en la proyección revisada; alcance exclusivamente nacional.",
                "end_date conserva recepción esperada, no vencimiento de contrato.",
            ]
            .map(str::to_owned),
        ),
        Phase::Processes => out.extend(
            [
                "Geografía de registro del comprador, no lugar de entrega o ejecución.",
                "Cohorte de primera publicación; end_date es recepción publicada.",
            ]
            .map(str::to_owned),
        ),
        Phase::Contracts => out.extend(
            [
                "Geografía de registro del comprador, no lugar de entrega o ejecución.",
                "Cohorte por firma; un contrato registrado no es una nueva licitación.",
            ]
            .map(str::to_owned),
        ),
    }
    if let (Some(start), Some(end)) = (scope.window_start, scope.window_end()) {
        out.push(format!(
            "Fechas publicadas desde {start} hasta antes de {end}. No confirman apertura ni renovación."
        ));
    }
    out
}
