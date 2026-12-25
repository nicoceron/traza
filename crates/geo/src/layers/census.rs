//! Census blocks of 2018, the same definition for every city.

use chrono::NaiveDate;

use super::{City, Field, Layer, Meaning, Note, Reading, Source, Stored, Theme};

pub(super) const DANE_TERMS: &str =
    "https://geoportal.dane.gov.co/acerca-del-geoportal/licencia-y-condiciones-de-uso/";
pub(super) const DANE_PAGE: &str =
    "https://geoportal.dane.gov.co/servicios/descarga-y-metadatos/datos-geoestadisticos/";

const AGES: [&str; 9] =
    ["0-9", "10-19", "20-29", "30-39", "40-49", "50-59", "60-69", "70-79", "80+"];

fn people(source: impl Into<String>, name: impl Into<String>, label: impl Into<String>) -> Field {
    Field::new(source, name, Meaning::Count, Stored::Integer, label)
        .unit("personas")
        .range(0, 100_000)
}

fn homes(source: impl Into<String>, name: impl Into<String>, label: impl Into<String>) -> Field {
    Field::new(source, name, Meaning::Count, Stored::Integer, label)
        .unit("viviendas")
        .range(0, 50_000)
}

fn fields() -> Vec<Field> {
    let mut fields = vec![
        Field::new(
            "COD_DANE_A",
            "block_code",
            Meaning::Code,
            Stored::Text,
            "Código de manzana DANE",
        ),
        people("TP27_PERSO", "persons", "Personas").drawn(),
        homes("TP16_HOG", "households", "Hogares").unit("hogares"),
        homes("TVIVIENDA", "dwellings", "Viviendas"),
        people("TP32_1_SEX", "men", "Hombres"),
        people("TP32_2_SEX", "women", "Mujeres"),
    ];
    fields.extend(AGES.iter().zip(1..).map(|(band, index)| {
        people(
            format!("TP34_{index}_EDA"),
            format!("age_{index}"),
            format!("Personas de {band} años"),
        )
    }));
    fields.extend([
        people("TP51PRIMAR", "edu_primary", "Primaria"),
        people("TP51SECUND", "edu_secondary", "Secundaria"),
        people("TP51SUPERI", "edu_higher", "Técnica, tecnológica o universitaria"),
        people("TP51POSTGR", "edu_postgraduate", "Posgrado"),
        people("TP51_13_ED", "edu_none", "Ninguno"),
        people("TP51_99_ED", "edu_unknown", "Sin información"),
        homes("TP14_1_TIP", "type_house", "Casa"),
        homes("TP14_2_TIP", "type_apartment", "Apartamento"),
        homes("TP14_3_TIP", "type_room", "Tipo cuarto"),
        homes("TP14_4_TIP", "type_indigenous", "Vivienda tradicional indígena"),
        homes("TP14_5_TIP", "type_ethnic", "Vivienda tradicional étnica"),
        homes("TP14_6_TIP", "type_other", "Otro tipo de vivienda"),
        homes("TP15_1_OCU", "occ_present", "Ocupada con personas presentes"),
        homes("TP15_2_OCU", "occ_absent", "Ocupada con personas ausentes"),
        homes("TP15_3_OCU", "occ_temporary", "Vivienda de uso temporal"),
        homes("TP15_4_OCU", "occ_vacant", "Desocupada"),
    ]);
    fields.extend((1..=6).map(|stratum| {
        homes(
            format!("TP19_EE_E{stratum}"),
            format!("stratum_{stratum}"),
            format!("Estrato {stratum}"),
        )
    }));
    fields.extend([
        homes("TP19_EE_E9", "stratum_unknown", "Sin estrato o sin información"),
        homes("TP19_EE_1", "electricity_yes", "Con energía eléctrica"),
        homes("TP19_ACU_1", "water_yes", "Con acueducto"),
        homes("TP19_ALC_1", "sewer_yes", "Con alcantarillado"),
        homes("TP19_GAS_1", "gas_yes", "Con gas natural"),
        homes("TP19_RECB1", "waste_yes", "Con recolección de basuras"),
        homes("TP19_INTE1", "internet_yes", "Con internet"),
    ]);
    fields
}

pub(super) fn layer(city: &'static City) -> Layer {
    Layer {
        id: format!("{}-census-2018", city.id),
        city,
        theme: Theme::Population,
        reading: Reading::CensusBlocks,
        title: "Población y vivienda por manzana · CNPV 2018".into(),
        name: "Población y vivienda, censo 2018".into(),
        description: "Manzanas censales del Marco Geoestadístico 2018 con los resultados \
            integrados del Censo Nacional de Población y Vivienda 2018 publicados por el DANE. Es \
            el conteo censal más reciente por manzana; no es una estimación de la población actual."
            .into(),
        about: "Personas, hogares y viviendas de cada manzana en el Censo Nacional de Población y \
            Vivienda de 2018, que publica el DANE. Es el conteo por manzana más reciente, no una \
            estimación de cuánta gente vive hoy."
            .into(),
        points: false,
        source: Source {
            service_url: "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2018/\
                Serv_CapaManzanaInt_2018/MapServer/0"
                .into(),
            scope_filter: format!("MPIO_CDPMP='{}'", city.divipola),
            title: "Manzanas censales con datos integrados CNPV 2018".into(),
            publisher: "DANE",
            landing_page: DANE_PAGE,
            terms_url: Some(DANE_TERMS),
            content_period: "Censo Nacional de Población y Vivienda 2018",
            content_date: NaiveDate::from_ymd_opt(2018, 10, 31),
            host_policy: "geo_dane_geoportal",
            page_size: 2_000,
            offset_m: None,
        },
        fields: fields(),
        tile_layer: "blocks",
        zooms: &[11, 12, 13, 14],
        notes: vec![
            Note(
                "Una manzana entra en la selección cuando su punto interior (punto sobre la \
                 superficie) está dentro del círculo; su población no se reparte por intersección \
                 parcial.",
                "Cada manzana tiene un punto interior. Si ese punto está dentro del círculo, la \
                 manzana cuenta completa, y si no, no cuenta. Su población no se reparte.",
            ),
            Note(
                "Los conteos son los publicados por el DANE para 2018. Valores negativos o fuera \
                 de rango se tratan como no publicados y se informan como faltantes.",
                "Las cifras son las que publicó el DANE para 2018. Un valor negativo o imposible \
                 se trata como un dato que falta, no como un cero.",
            ),
            Note(
                "La distribución por estrato corresponde a viviendas con energía eléctrica según \
                 el estrato de la tarifa, tal como lo publica el censo.",
                "El estrato es el de la tarifa de energía, así que solo cuenta las viviendas con \
                 ese servicio. Así lo publica el censo.",
            ),
            Note(
                "La exposición a amenazas asigna cada manzana a la categoría más alta del \
                 polígono de amenaza que contiene su punto interior (POT Decreto 555 de 2021).",
                "En las amenazas de Bogotá, cada manzana cuenta en el nivel más alto de la zona \
                 donde cae su punto interior, según el plan de ordenamiento de 2021 (Decreto 555).",
            ),
        ],
        max_radius_m: 5_000,
        id_limit: 20_000,
        map_field: "persons",
        breaks: &[0, 50, 150, 400, 900],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: None,
    }
}
