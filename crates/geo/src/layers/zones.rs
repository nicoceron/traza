//! Bogotá layers that cover ground: land value, use, stratification and hazards.

use chrono::NaiveDate;

use super::{BOGOTA, Categories, Field, Layer, Meaning, Note, Reading, Source, Stored, Theme};

pub(super) const CC_BY: &str = "https://creativecommons.org/licenses/by/4.0/";
pub(super) const CATASTRO: &str = "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services";
const SIRE: &str = "https://app10.sire.gov.co/server/rest/services/Z_Normativo_Vigente";

const USES: Categories = &[
    ("Residencial", "Residencial"),
    ("Comercio y oficinas", "Comercio y oficinas"),
    ("Dotacional", "Dotacional"),
    ("Industrial", "Industrial"),
    ("Bodegas", "Bodegas"),
    ("Depósitos y parqueaderos", "Depósitos y parqueaderos"),
    ("Otros", "Otros"),
];

const STRATA: Categories = &[
    ("1", "Estrato 1"),
    ("2", "Estrato 2"),
    ("3", "Estrato 3"),
    ("4", "Estrato 4"),
    ("5", "Estrato 5"),
    ("6", "Estrato 6"),
    ("0", "Sin estrato"),
    ("9", "Sin estrato"),
    ("7", "Sin información"),
];

const HAZARD_LEVELS: Categories = &[
    ("3", "Amenaza alta"),
    ("2", "Amenaza media"),
    ("1", "Amenaza baja"),
    ("13", "Área no zonificable"),
];

/// What every zone layer shares. Each one then sets what is its own.
fn zone(
    id: &str,
    theme: Theme,
    title: &str,
    name: &str,
    source: Source,
    fields: Vec<Field>,
    notes: &[Note],
) -> Layer {
    let exact = Note(
        "Las áreas se calculan como la intersección exacta de cada polígono con el círculo, en \
         MAGNA-SIRGAS origen nacional (EPSG:9377).",
        "Cada área se recorta justo en el borde del círculo y se mide en la proyección oficial de \
         Colombia.",
    );
    Layer {
        id: id.into(),
        city: BOGOTA,
        theme,
        reading: Reading::Zones,
        title: title.into(),
        name: name.into(),
        description: String::new(),
        about: String::new(),
        points: false,
        source: Source { title: title.into(), ..source },
        fields,
        tile_layer: "zones",
        zooms: &[11, 12, 13, 14],
        notes: std::iter::once(&exact).chain(notes).copied().collect(),
        max_radius_m: 5_000,
        id_limit: 0,
        map_field: "",
        breaks: &[],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: None,
    }
}

fn catastro(service: &str, scope: &str, publisher: &'static str) -> Source {
    Source {
        service_url: format!("{CATASTRO}/{service}"),
        scope_filter: scope.into(),
        title: String::new(),
        publisher,
        landing_page: "",
        terms_url: Some(CC_BY),
        content_period: "Vigencia catastral 2026",
        content_date: NaiveDate::from_ymd_opt(2026, 1, 1),
        host_policy: "geo_catastro_bogota",
        page_size: 2_000,
        offset_m: None,
    }
}

const DISTRICT_CADASTRE: &str = "Unidad Administrativa Especial de Catastro Distrital · IDECA";
const YEAR_2026: &str = "ANO = DATE '2026-01-01'";

pub(super) fn land_value() -> Layer {
    let layer = zone(
        "bogota-land-value-2026",
        Theme::Land,
        "Valor de referencia del suelo por manzana · 2026",
        "Valor de referencia del suelo, 2026",
        Source {
            landing_page: "https://datosabiertos.bogota.gov.co/dataset/\
                valor-de-referencia-por-metro-cuadrado-de-terreno",
            ..catastro("catastro/valorreferencia/MapServer/0", YEAR_2026, DISTRICT_CADASTRE)
        },
        vec![
            Field::new("MANCODIGO", "block_code", Meaning::Code, Stored::Text, "Manzana catastral"),
            Field::new(
                "V_REF",
                "value_cop_m2",
                Meaning::Measure,
                Stored::Decimal,
                "Valor de referencia del terreno",
            )
            .unit("COP/m²")
            .range(1, 200_000_000)
            .drawn(),
        ],
        &[Note(
            "El valor medio se pondera por el área de cada manzana dentro del círculo; es una \
             referencia catastral, no un precio de transacción.",
            "El promedio da más peso a las manzanas que ocupan más área del círculo. Es una \
             referencia del catastro, no el precio de una venta.",
        )],
    );
    Layer {
        description: "Mediana del valor comercial por metro cuadrado de terreno en cada manzana \
            (valor de referencia de Catastro Bogotá, vigencia 2026)."
            .into(),
        about: "Cuánto vale el metro cuadrado de terreno en cada manzana, según el valor de \
            referencia del catastro para 2026. Es la mediana de la manzana."
            .into(),
        map_field: "value_cop_m2",
        breaks: &[0, 1_000_000, 2_000_000, 3_000_000, 5_000_000, 8_000_000],
        zone_value: Some("value_cop_m2"),
        value_edges: &[
            0,
            500_000,
            1_000_000,
            2_000_000,
            3_000_000,
            5_000_000,
            8_000_000,
            200_000_001,
        ],
        ..layer
    }
}

pub(super) fn land_use() -> Layer {
    let layer = zone(
        "bogota-land-use-2026",
        Theme::Land,
        "Uso económico predominante por manzana · 2026",
        "Uso económico predominante, 2026",
        Source {
            landing_page: "https://datosabiertos.bogota.gov.co/dataset/\
                uso-predominante-por-manzana",
            ..catastro("catastro/usopredominante/MapServer/0", YEAR_2026, DISTRICT_CADASTRE)
        },
        vec![
            Field::new("MANCODIGO", "block_code", Meaning::Code, Stored::Text, "Manzana catastral"),
            Field::new(
                "GRUPOUSOECON",
                "use_group",
                Meaning::Category,
                Stored::Text,
                "Uso predominante",
            )
            .categories(USES)
            .drawn(),
        ],
        &[],
    );
    Layer {
        description: "Grupo de uso económico con mayor área construida en cada manzana, según \
            Catastro Bogotá (vigencia 2026)."
            .into(),
        about: "El uso económico que más área construida tiene en cada manzana, según el catastro \
            de 2026."
            .into(),
        map_field: "use_group",
        zone_category: Some("use_group"),
        ..layer
    }
}

pub(super) fn stratification() -> Layer {
    let layer = zone(
        "bogota-stratification",
        Theme::Land,
        "Estratificación socioeconómica por manzana",
        "Estratificación socioeconómica",
        Source {
            landing_page: "https://datosabiertos.bogota.gov.co/dataset/\
                estratificacion-socioeconomica-urbana",
            content_period: "Actos de estratificación vigentes (republicados en noviembre de 2025)",
            content_date: None,
            ..catastro(
                "ordenamientoterritorial/estratificacion/MapServer/1",
                "1=1",
                "Secretaría Distrital de Planeación · IDECA",
            )
        },
        vec![
            Field::new("CODIGO_MANZANA", "block_code", Meaning::Code, Stored::Text, "Manzana"),
            Field::new("ESTRATO", "stratum", Meaning::Category, Stored::Text, "Estrato")
                .categories(STRATA)
                .drawn(),
        ],
        &[Note(
            "Los códigos 0 y 9 de la fuente significan «sin estrato» y se muestran juntos; el \
             código 7 significa «sin información».",
            "«Sin estrato» reúne dos códigos de la fuente, el 0 y el 9. El código 7 quiere decir \
             «sin información».",
        )],
    );
    Layer {
        description: "Estrato asignado a cada manzana por la Secretaría Distrital de Planeación \
            según los actos administrativos vigentes."
            .into(),
        about: "El estrato que la Secretaría Distrital de Planeación asignó a cada manzana en los \
            actos administrativos vigentes."
            .into(),
        map_field: "stratum",
        zone_category: Some("stratum"),
        ..layer
    }
}

fn hazard(key: &str, name: &str, service: &str) -> Layer {
    let layer = zone(
        &format!("bogota-hazard-{key}"),
        Theme::Hazard,
        &format!("Amenaza por {name} · POT 2021"),
        &format!("Amenaza por {name}"),
        Source {
            service_url: format!("{SIRE}/{service}"),
            scope_filter: "1=1".into(),
            title: String::new(),
            publisher: "IDIGER · Secretaría Distrital de Planeación",
            landing_page: "https://datosabiertos.bogota.gov.co/dataset/amenazas-pot-bogota",
            terms_url: Some(CC_BY),
            content_period: "Plan de Ordenamiento Territorial, Decreto 555 de 2021",
            content_date: NaiveDate::from_ymd_opt(2021, 12, 29),
            host_policy: "geo_sire_idiger",
            // The service answers 1,000 of these detailed polygons with a gateway error.
            page_size: 200,
            offset_m: Some(0.25),
        },
        vec![
            Field::new(
                "categorizacion_amenaza",
                "level",
                Meaning::Category,
                Stored::Text,
                "Categoría de amenaza",
            )
            .categories(HAZARD_LEVELS)
            .drawn(),
            Field::new("clase_suelo", "land_class", Meaning::Code, Stored::Text, "Clase de suelo"),
        ],
        &[
            Note(
                "Las geometrías se leen del visor normativo del IDIGER (SIRE); la misma capa se \
                 publica con licencia CC BY 4.0 en el portal de datos abiertos de Bogotá.",
                "El dibujo viene del visor de normas del IDIGER. La misma capa está en el portal \
                 de datos abiertos de Bogotá con licencia CC BY 4.0.",
            ),
            Note(
                "Es zonificación de amenaza normativa, no un pronóstico ni un evento ocurrido.",
                "Es lo que marca la norma. No es un pronóstico ni quiere decir que ya haya \
                 ocurrido.",
            ),
            Note(
                "El servidor generaliza los bordes con una tolerancia de 0,25 m: la fuente \
                 publica vértices a escala de centímetros que no cambian áreas ni asignaciones a \
                 esa escala.",
                "La fuente entrega los bordes simplificados hasta 25 centímetros. A esa escala no \
                 cambian las áreas ni lo que cae en cada zona.",
            ),
        ],
    );
    Layer {
        description: format!(
            "Zonificación normativa de amenaza por {name} del Plan de Ordenamiento Territorial de \
             Bogotá (Decreto 555 de 2021), elaborada por el IDIGER."
        ),
        about: format!(
            "Las zonas con amenaza por {name} que marca el Plan de Ordenamiento Territorial de \
             Bogotá (Decreto 555 de 2021). Las elaboró el IDIGER, la entidad del distrito que \
             gestiona los riesgos."
        ),
        map_field: "level",
        zone_category: Some("level"),
        precedence: &["3", "2", "1", "13"],
        ..layer
    }
}

pub(super) fn hazards() -> [Layer; 4] {
    [
        hazard("flood", "inundación", "AmenazaRiesgo_Inundacion_POT/FeatureServer/3"),
        hazard("ponding", "encharcamiento", "Amenaza_Encharcamiento_POT/FeatureServer/0"),
        hazard(
            "landslide",
            "movimientos en masa",
            "AmenazaRiesgo_Movimientos_Masa_POT/FeatureServer/2",
        ),
        hazard(
            "torrential",
            "avenidas torrenciales",
            "AmenazaRiesgo_Avenidas_Torrenciales_POT/FeatureServer/2",
        ),
    ]
}
