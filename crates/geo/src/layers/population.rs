//! The 2026 projection of Bogotá: a table of the planning office joined, one to one, to the
//! limits of its 112 zones.

use serde_json::{Value, json};

use super::{
    BOGOTA, Field, Layer, Meaning, Note, Reading, Source, Stored, Theme,
    zones::{CATASTRO, CC_BY},
};

/// Five-year age groups, as the table names them.
pub const AGES: [&str; 18] = [
    "0-4",
    "5-9",
    "10-14",
    "15-19",
    "20-24",
    "25-29",
    "30-34",
    "35-39",
    "40-44",
    "45-49",
    "50-54",
    "55-59",
    "60-64",
    "65-69",
    "70-74",
    "75-79",
    "80-84",
    "85 y más",
];

/// Column of the table that holds the total of an age group.
pub fn total_of(age: &str) -> String {
    format!("Total_{}", age.replace('-', "_"))
}

/// The one file whose figures are joined to the limits. A different file is a different edition
/// and has to be reviewed before it can be used.
#[derive(Debug, PartialEq)]
pub struct Table {
    pub url: &'static str,
    pub sha256: &'static str,
    pub bytes: u64,
    pub landing_page: &'static str,
    pub published: &'static str,
    pub year: i64,
    pub sheet: &'static str,
    pub input_rows: usize,
    pub zones: usize,
    pub scope: &'static str,
    /// Columns of the limits that identify and name each zone.
    pub code_field: &'static str,
    pub name_field: &'static str,
}

pub static TABLE: Table = Table {
    url: "https://datosabiertos.bogota.gov.co/dataset/0f1fb76a-1595-43d5-9257-0abcc3db908a/\
          resource/96583ea9-9c0b-40c3-9797-156d173eb734/download/\
          202503_upz_proyeccion_retroproyeccion_poblacion_2005_2035.ods",
    sha256: "a7ad5aad19081af63d85bfc5ff80db5d066030d2a06e6a88df71ba9eb2dbe4eb",
    bytes: 1_954_607,
    landing_page: "https://datosabiertos.bogota.gov.co/dataset/\
                   proyecciones-y-retroproyecciones-de-poblacion-2005-2035",
    published: "2025-05-14",
    year: 2026,
    sheet: "Hoja1",
    input_rows: 3472,
    zones: 112,
    scope: "Cabecera Municipal",
    code_field: "CODIGO_UPZ",
    name_field: "NOMBRE",
};

impl Table {
    pub fn describe(&self) -> Value {
        json!({
            "title": "Proyecciones y retroproyecciones de población por UPZ, edición marzo 2025",
            "publisher": "Secretaría Distrital de Planeación (SDP)",
            "service_url": self.url,
            "landing_page": self.landing_page,
            "terms_url": CC_BY,
            "scope_filter": "Municipio 11001; Área=Cabecera Municipal; AÑO=2026;112 UPZ",
            "content_period": format!(
                "Proyección 2026, Cabecera Municipal; edición marzo 2025; publicación {}",
                self.published
            ),
            "content_date": null,
        })
    }

    pub(super) fn definition(&self) -> Value {
        json!({
            "file_url": self.url,
            "file_sha256": self.sha256,
            "file_bytes": self.bytes,
            "landing_page": self.landing_page,
            "publication_date": self.published,
            "year": self.year,
            "sheet": self.sheet,
            "input_rows": self.input_rows,
            "selected_rows": self.zones,
            "population_scope": self.scope,
            "boundary_code_field": self.code_field,
            "boundary_name_field": self.name_field,
            "descriptor": self.describe(),
        })
    }
}

pub(super) fn layer() -> Layer {
    let people = |source: String, name: String, label: &str| {
        Field::new(source, name, Meaning::Count, Stored::Big, label)
            .unit("personas")
            .range(0, 10_000_000)
    };
    let mut fields = vec![
        Field::new("Código UPZ", "upz_code", Meaning::Code, Stored::Text, "Código UPZ").drawn(),
        Field::new("Nombre UPZ", "upz_name", Meaning::Category, Stored::Text, "UPZ").drawn(),
        people("Total".into(), "persons".into(), "Población proyectada 2026 por UPZ completa")
            .drawn(),
        people("Total_Hombres".into(), "men".into(), "Hombres"),
        people("Total_Mujeres".into(), "women".into(), "Mujeres"),
    ];
    let ages = AGES.iter().enumerate();
    fields.extend(ages.map(|(index, age)| people(total_of(age), format!("age_{index}"), age)));
    Layer {
        id: "bogota-population-upz-2026".into(),
        city: BOGOTA,
        theme: Theme::Population,
        reading: Reading::PopulationZones,
        title: "Población proyectada por UPZ · 2026 · Cabecera Municipal".into(),
        name: "Población proyectada por zona, 2026".into(),
        description: "Proyección SDP 2026 para las 112 UPZ de la Cabecera Municipal de Bogotá, \
            edición marzo 2025. Son zonas estadísticas completas, no población medida dentro de \
            un círculo. No incluye la población rural del municipio."
            .into(),
        about: "Cuántas personas proyecta la Secretaría Distrital de Planeación para 2026 en cada \
            una de las 112 zonas del área urbana, las UPZ. No incluye la población rural."
            .into(),
        points: false,
        source: Source {
            service_url: format!(
                "{CATASTRO}/ordenamientoterritorial/unidadplaneamientozonal/MapServer/0"
            ),
            scope_filter: "1=1".into(),
            title: "Unidad de Planeamiento Zonal · 112 UPZ históricas".into(),
            publisher: "Secretaría Distrital de Planeación · IDECA",
            landing_page: "https://www.ideca.gov.co/node/2079",
            terms_url: Some(CC_BY),
            content_period: "UPZ históricas, Decreto 190 de 2004; límites publicados por SDP",
            content_date: None,
            host_policy: "geo_catastro_bogota",
            page_size: 2_000,
            offset_m: None,
        },
        fields,
        tile_layer: "population_zones",
        zooms: &[10, 11, 12, 13, 14],
        notes: vec![
            Note(
                "Se suman UPZ completas cuyo punto interior está dentro del círculo. El total \
                 corresponde a esas UPZ; NO estima población dentro del círculo ni reparte \
                 personas por área.",
                "Se suman zonas completas, las que tienen su punto interior dentro del círculo. \
                 El total es el de esas zonas y no estima cuánta gente vive en el círculo.",
            ),
            Note(
                "Proyección SDP 2026, Cabecera Municipal de Bogotá, edición marzo 2025: 112 UPZ \
                 históricas. No es el censo 2018 ni el total municipal que incluye población \
                 rural.",
                "Es la proyección para 2026 de la edición de marzo de 2025. No es el censo de \
                 2018 ni el total del municipio, que incluye la población rural.",
            ),
            Note(
                "Unión exacta uno a uno: Código UPZ de la tabla y CODIGO_UPZ del límite, \
                 normalizados como enteros decimales. Sin redistribución a manzanas ni hogares \
                 inferidos.",
                "Cada fila de la tabla se une con el límite de su zona por el código de la UPZ, \
                 una a una. No se reparte gente entre manzanas ni se deducen hogares.",
            ),
            Note(
                "La tabla publica resultados de fórmulas en caché. Se verifican sumas por sexo y \
                 edad contra cada total publicado antes de la unión.",
                "La tabla trae cuentas ya hechas. Antes de usarlas se comprueba que las personas \
                 por sexo y por edad sumen el total de cada zona.",
            ),
        ],
        max_radius_m: 5_000,
        id_limit: 112,
        map_field: "persons",
        breaks: &[0, 25_000, 50_000, 100_000, 200_000, 400_000],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: Some(&TABLE),
    }
}
