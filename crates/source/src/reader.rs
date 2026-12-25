//! What each group of sources reads, and the columns its readers cannot do without.

use std::collections::BTreeMap;

use serde::Serialize;
use traza_kit::digest;
use traza_net::lake::{Kind, PORTAL};

use crate::{
    capability::{BUYERS, DECISIONS, DIRECTORY, LOOKUP, PROFILES, SCREENING, SPENDING, SURVEYS},
    catalog, contract,
};

/// A table of the national portal.
#[derive(Debug, PartialEq, Eq)]
pub struct Table {
    pub dataset: &'static str,
    /// Name people read.
    pub role: &'static str,
    /// Version of the reader that was written for it.
    pub version: &'static str,
    /// Columns the reader was written for, with the type the portal gives them or `any`.
    pub columns: &'static [(&'static str, &'static str)],
    /// How many of those columns, counted from the first, it cannot do without.
    pub needs: usize,
}

/// Type of a code that a reader only groups or counts, so whatever the portal gives will do.
const ANY: &str = "any";

/// The directory of companies, the one table whose versions people accept one by one.
pub const COMPANIES: Table = Table {
    dataset: "6cat-2gcs",
    role: "Directorio de empresas de Supersociedades",
    version: "supersoc-company-directory/1",
    columns: &[
        ("nit", "number"),
        ("raz_n_social", "text"),
        ("a_o_de_corte", "number"),
        ("supervisor", "text"),
        ("regi_n", "text"),
        ("departamento_domicilio", "text"),
        ("ciudad_domicilio", "text"),
        ("ciiu", "number"),
        ("macrosector", "text"),
        ("ingresos_operacionales", "text"),
        ("ganancia_p_rdida", "text"),
        ("total_activos", "text"),
        ("total_pasivos", "text"),
        ("total_patrimonio", "text"),
    ],
    needs: 3,
};

const REGISTRY: Table = Table {
    dataset: "c82u-588k",
    role: "Registro Único Empresarial, RUES",
    version: "rues-corporate-directory/1",
    columns: &[
        ("codigo_camara", "text"),
        ("camara_comercio", "text"),
        ("matricula", "text"),
        ("razon_social", "text"),
        ("nit", "text"),
        ("digito_verificacion", "text"),
        ("codigo_organizacion_juridica", "text"),
        ("organizacion_juridica", "text"),
        ("codigo_categoria_matricula", "text"),
        ("categoria_matricula", "text"),
        ("codigo_estado_matricula", "text"),
        ("estado_matricula", "text"),
    ],
    needs: 12,
};

const LOOKED_UP: Table = Table {
    dataset: "6cat-2gcs",
    role: "Empresas que reportan a Supersociedades",
    version: "supersoc-organization-lookup/1",
    columns: &[
        ("nit", "number"),
        ("raz_n_social", "text"),
        ("a_o_de_corte", "number"),
        ("departamento_domicilio", "text"),
        ("ciudad_domicilio", "text"),
        ("ciiu", "number"),
    ],
    needs: 6,
};

const PLANS: Table = Table {
    dataset: "9sue-ezhx",
    role: "Planes anuales de compra, SECOP II",
    version: "buyer-discovery/1",
    columns: &[
        ("identificador_unico", "text"),
        ("nombre_entidad", "text"),
        ("nit_entidad", "text"),
        ("descripcion", "text"),
        ("categorias_unspsc", "text"),
        ("annio", "number"),
        ("fecha_esperada_de_inicio", "text"),
        ("fecha_esperada_de_recepcion", "text"),
        ("url_proceso", "url"),
    ],
    needs: 9,
};

const PROCESSES: Table = Table {
    dataset: "p6dx-8zbt",
    role: "Procesos de contratación, SECOP II",
    version: "buyer-discovery/1",
    columns: &[
        ("id_del_proceso", "text"),
        ("entidad", "text"),
        ("nit_entidad", "text"),
        ("departamento_entidad", "text"),
        ("ciudad_entidad", "text"),
        ("descripci_n_del_procedimiento", "text"),
        ("codigo_principal_de_categoria", "text"),
        ("estado_del_procedimiento", "text"),
        ("fecha_de_publicacion_del", "calendar_date"),
        ("fecha_de_recepcion_de", "calendar_date"),
        ("urlproceso", "url"),
    ],
    needs: 11,
};

const CONTRACTS: Table = Table {
    dataset: "jbjy-vk9h",
    role: "Contratos registrados, SECOP II",
    version: "buyer-discovery/1",
    columns: &[
        ("id_contrato", "text"),
        ("nombre_entidad", "text"),
        ("nit_entidad", "number"),
        ("departamento", "text"),
        ("ciudad", "text"),
        ("descripcion_del_proceso", "text"),
        ("codigo_de_categoria_principal", "text"),
        ("estado_contrato", "text"),
        ("fecha_de_firma", "calendar_date"),
        ("fecha_de_fin_del_contrato", "calendar_date"),
        ("urlproceso", "url"),
    ],
    needs: 11,
};

const CROPS: Table = Table {
    dataset: "uejq-wxrr",
    role: "Evaluaciones agropecuarias municipales, UPRA",
    version: "eva-crop-supply/2",
    columns: &[
        ("c_digo_dane_departamento", "text"),
        ("a_o", "number"),
        ("c_digo_del_cultivo", ANY),
        ("cultivo", "text"),
        ("estado_f_sico_del_cultivo", "text"),
        ("ciclo_del_cultivo", "text"),
        ("producci_n", "number"),
        ("rea_cosechada", "number"),
    ],
    needs: 8,
};

const TOURISM: Table = Table {
    dataset: "thwd-ivmp",
    role: "Registro Nacional de Turismo",
    version: "rnt-registration-cohort/1",
    columns: &[
        ("cod_dpto", "number"),
        ("ano", "text"),
        ("categoria", "text"),
        ("estado_rnt", "text"),
        ("codigo_rnt", ANY),
    ],
    needs: 5,
};

const PURCHASES: Table = Table {
    dataset: "jbjy-vk9h",
    role: "Contratos por departamento del comprador, SECOP II",
    version: "secop2-buyer-contract-aggregates/1",
    columns: &[
        ("departamento", "text"),
        ("fecha_de_firma", "calendar_date"),
        ("id_contrato", "text"),
        ("valor_del_contrato", "number"),
        ("tipo_de_contrato", "text"),
        ("modalidad_de_contratacion", "text"),
        ("sector", "text"),
    ],
    needs: 7,
};

const SPENT: Table = Table {
    dataset: "4f7r-epif",
    role: "Ejecución de gastos, Contraloría",
    version: "public-spending/1",
    columns: &[
        ("codigo_entidad", "text"),
        ("nombre_entidad", "text"),
        ("periodo", "text"),
        ("cuenta", "text"),
        ("nombre_cuenta", "text"),
        ("cod_vigencia_del_gasto", "text"),
        ("nom_vigencia_del_gasto", "text"),
        ("nom_seccion_presupuestal", "text"),
        ("cod_programatico_mga", "text"),
        ("nom_programatico_mga", "text"),
        ("nom_fuentes_financiacion", "text"),
        ("bpin", "text"),
        ("compromisos", "number"),
        ("obligaciones", "number"),
        ("pagos", "number"),
    ],
    needs: 15,
};

const PROJECTS: Table = Table {
    dataset: "uwns-mbwd",
    role: "Contratos de los proyectos de inversión, DNP",
    version: "public-spending/1",
    columns: &[
        ("bpin", "text"),
        ("nombreproyecto", "text"),
        ("estadoproyecto", "text"),
        ("horizonte", "text"),
        ("referenciacontrato", "text"),
        ("documentoproveedor", "text"),
        ("proveedor", "text"),
        ("valorcontrato", "text"),
        ("vigenciacontrato", "text"),
        ("estadocontrato", "text"),
        ("objetodelcontrato", "text"),
        ("urlproceso", "text"),
    ],
    needs: 12,
};

const BODIES: Table = Table {
    dataset: "5c7g-ptic",
    role: "Entidades públicas, Contaduría",
    version: "public-spending/1",
    columns: &[
        ("id_entidad", "number"),
        ("razon_social", "text"),
        ("nit", "text"),
        ("ciudad", "text"),
        ("departamento", "text"),
        ("a_o", "number"),
    ],
    needs: 6,
};

/// Official lists whose meaning somebody reviews, by the address they are read from.
const LISTS: [(&str, &str, &str); 3] = [
    (
        "sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV",
        "Lista de sanciones de la OFAC",
        "ofac-organization-names/1",
    ),
    (
        "sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/ALT.CSV",
        "Otros nombres de la lista de la OFAC",
        "ofac-organization-names/1",
    ),
    (
        "scsanctions.un.org/resources/xml/en/consolidated.xml",
        "Lista de sanciones de la ONU",
        "unsc-organization-names/3:primary-strong/1",
    ),
];

/// The rest of the lists that are asked together with them.
const OTHER_LISTS: [(&str, &str); 8] = [
    (
        "webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content",
        "Sanciones financieras de la Unión Europea",
    ),
    (
        "apigwext.worldbank.org/dvsvc/v1.0/json/APPLICATION/ADOBE_EXPRNCE_MGR/FIRM/SANCTIONED_FIRM",
        "Inhabilitados por el Banco Mundial",
    ),
    ("www.datos.gov.co:jr8e-e8tu", "Responsables fiscales, Contraloría"),
    ("www.datos.gov.co:iaeu-rcn6", "Sanciones disciplinarias, Procuraduría"),
    ("www.datos.gov.co:it5q-hg94", "Multas y sanciones en SECOP II"),
    ("www.datos.gov.co:4n4q-k399", "Multas y sanciones en SECOP I"),
    ("www.datos.gov.co:73dx-n59j", "Multas de protección al consumidor, SIC"),
    ("www.datos.gov.co:rq4n-pzga", "Sanciones sanitarias, INVIMA"),
];

impl Table {
    /// `www.datos.gov.co:6cat-2gcs`
    pub fn identity(&self) -> String {
        format!("{PORTAL}:{}", self.dataset)
    }

    /// Digest of the columns the reader was written for.
    pub fn schema_sha256(&self) -> String {
        digest(&self.columns.iter().copied().collect::<BTreeMap<_, _>>())
    }

    pub fn needed(&self) -> &'static [(&'static str, &'static str)] {
        &self.columns[..self.needs]
    }

    /// Compares the columns a table has now with the ones the reader was written for.
    pub fn compare(&self, found: &[(String, Kind)]) -> Changes {
        let mut changes = Changes::default();
        for (index, (name, kind)) in self.columns.iter().enumerate() {
            let now = found.iter().find(|(column, _)| column == name).map(|(_, kind)| *kind);
            let expected = (*kind != ANY).then(|| Kind::of(kind));
            if now.is_some() && (expected.is_none() || expected == now) {
                continue;
            }
            let change = Change { column: name, expected, now };
            if index < self.needs {
                changes.breaking.push(change);
            } else {
                changes.minor.push(change);
            }
        }
        changes
    }
}

/// A column that is gone or that holds something else.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Change {
    pub column: &'static str,
    /// `None` when any type will do.
    pub expected: Option<Kind>,
    /// `None` when the table no longer has it.
    pub now: Option<Kind>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Changes {
    /// The reader cannot work without these.
    pub breaking: Vec<Change>,
    pub minor: Vec<Change>,
}

/// Tables of the national portal that a group reads.
pub fn tables(capability: &str) -> &'static [Table] {
    match capability {
        LOOKUP => &[LOOKED_UP],
        DIRECTORY => &[COMPANIES, REGISTRY],
        BUYERS => &[PLANS, PROCESSES, CONTRACTS],
        DECISIONS => &[CROPS, TOURISM, PURCHASES],
        SPENDING => &[SPENT, PROJECTS, BODIES],
        _ => &[],
    }
}

/// One place a group reads from.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Source {
    pub source_identity: String,
    pub role: String,
    pub version: Option<String>,
}

/// Every place a group reads from. City layers and the series of DANE come from their
/// descriptions, because the installation stores the data itself.
pub fn sources(capability: &str) -> Vec<Source> {
    let source = |identity: &str, role: &str, version: Option<&str>| Source {
        source_identity: identity.into(),
        role: role.into(),
        version: version.map(Into::into),
    };
    match capability {
        SCREENING => {
            let reviewed =
                LISTS.iter().map(|(url, role, version)| source(url, role, Some(version)));
            let others = OTHER_LISTS.iter().map(|(url, role)| source(url, role, None));
            reviewed.chain(others).collect()
        }
        SURVEYS => {
            let role = "Encuestas y resultados que publica el DANE";
            vec![source("dane:survey-discovery", role, None)]
        }
        id if id == PROFILES || catalog::layer_of(id).is_some() => contract::all()
            .iter()
            .filter(|contract| contract.used_by.iter().any(|user| user == id))
            .map(|contract| Source {
                source_identity: contract.source_identity.clone(),
                role: format!("{}, {}", contract.title, contract.publisher),
                version: None,
            })
            .collect(),
        id => tables(id)
            .iter()
            .map(|table| source(&table.identity(), table.role, Some(table.version)))
            .collect(),
    }
}

/// Groups that rely on a description of what the data means.
pub fn users(mapping: &str) -> Vec<String> {
    if mapping.starts_with("dane-aggregate:") {
        return vec![PROFILES.into()];
    }
    if catalog::layer_of(mapping).is_some() {
        return vec![mapping.into()];
    }
    let read = [LOOKUP, DIRECTORY, BUYERS, DECISIONS, SPENDING]
        .into_iter()
        .filter(|id| tables(id).iter().any(|table| table.version == mapping));
    let listed =
        LISTS.iter().any(|(_, _, version)| *version == mapping).then_some(SCREENING).into_iter();
    read.chain(listed).map(Into::into).collect()
}
