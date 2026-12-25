//! Bogotá layers of single things: buildings, road crashes and facilities.

use chrono::NaiveDate;

use super::{
    BOGOTA, Categories, Derived, Field, Layer, Meaning, Note, Reading, Source, Stored, Theme,
    census::{DANE_PAGE, DANE_TERMS},
    zones::{CATASTRO, CC_BY},
};

const YES_NO: Categories = &[("0", "No"), ("1", "Sí")];

pub const SEVERITY: Categories =
    &[("CON MUERTOS", "Con muertos"), ("CON HERIDOS", "Con heridos"), ("SOLO DANOS", "Solo daños")];

const CRASH_CLASS: Categories = &[
    ("CHOQUE", "Choque"),
    ("ATROPELLO", "Atropello"),
    ("CAIDA DE OCUPANTE", "Caída de ocupante"),
    ("VOLCAMIENTO", "Volcamiento"),
    ("INCENDIO", "Incendio"),
    ("AUTOLESION", "Autolesión"),
    ("OTRO", "Otro"),
];

const WEEKDAYS: Categories = &[
    ("1", "Lunes"),
    ("2", "Martes"),
    ("3", "Miércoles"),
    ("4", "Jueves"),
    ("5", "Viernes"),
    ("6", "Sábado"),
    ("7", "Domingo"),
];

pub(super) fn buildings() -> Layer {
    let small = |source: &str, name: &str, meaning, label: &str| {
        Field::new(source, name, meaning, Stored::Small, label)
    };
    Layer {
        id: "bogota-buildings".into(),
        city: BOGOTA,
        theme: Theme::Buildings,
        reading: Reading::Buildings,
        title: "Construcciones · Catastro Bogotá".into(),
        name: "Construcciones del catastro".into(),
        description: "Bloques de construcción del catastro de Bogotá con número de pisos, \
            sótanos, voladizos y nivel de arranque. Cada registro es un bloque catastral (un \
            edificio puede tener varios), no un edificio físico único."
            .into(),
        about: "Las construcciones del catastro de Bogotá, con sus pisos, sótanos y voladizos. \
            Cada registro es un bloque, y un edificio puede tener varios."
            .into(),
        points: false,
        source: Source {
            service_url: format!("{CATASTRO}/catastro/construccion/MapServer/0"),
            scope_filter: "1=1".into(),
            title: "Construcción (capa 0)".into(),
            publisher: "Unidad Administrativa Especial de Catastro Distrital · IDECA",
            landing_page: "https://datosabiertos.bogota.gov.co/dataset/construccion",
            terms_url: Some(CC_BY),
            content_period: "Capa catastral en línea, vigente a la fecha de consulta",
            content_date: None,
            host_policy: "geo_catastro_bogota",
            page_size: 2_000,
            offset_m: None,
        },
        fields: vec![
            Field::new(
                "CONCODIGO",
                "building_code",
                Meaning::Code,
                Stored::Text,
                "Identificador catastral",
            ),
            Field::new("LOTECODIGO", "lot_code", Meaning::Code, Stored::Text, "Código de lote"),
            small("CONNPISOS", "floors", Meaning::Measure, "Pisos")
                .unit("pisos")
                .range(1, 150)
                .drawn(),
            Field::new(
                "CONALTURA",
                "level_offset",
                Meaning::Measure,
                Stored::Decimal,
                "Nivel de arranque del bloque",
            )
            .unit("pisos")
            .range(-10, 10)
            .drawn(),
            small("CONNSOTANO", "basements", Meaning::Measure, "Sótanos")
                .unit("sótanos")
                .range(0, 20),
            small("CONTSEMIS", "semi_basement", Meaning::Flag, "Semisótano").categories(YES_NO),
            small("CONVOLADIZ", "cantilever", Meaning::Flag, "Voladizo").categories(YES_NO).drawn(),
            small("CONMEJORA", "improvement", Meaning::Flag, "Mejora sobre predio ajeno")
                .categories(YES_NO)
                .drawn(),
        ],
        tile_layer: "buildings",
        zooms: &[15],
        notes: vec![
            Note(
                "Un bloque entra en la selección cuando su punto interior está dentro del círculo.",
                "Un bloque cuenta completo cuando su punto interior está dentro del círculo.",
            ),
            Note(
                "La altura 3D es esquemática: (nivel de arranque + pisos) x 3 m. El catastro no \
                 publica alturas en metros; CONALTURA es un desplazamiento en pisos (por ejemplo, \
                 un voladizo que arranca en el piso 1).",
                "El relieve da 3 metros a cada piso. El catastro no publica alturas en metros, \
                 solo cuántos pisos tiene cada bloque y en cuál empieza, como un voladizo que \
                 arranca en el piso 1.",
            ),
            Note(
                "El área construida estimada es huella x pisos publicados; no incluye sótanos ni \
                 mezzanines y no sustituye el área catastral oficial.",
                "El área construida es un cálculo, la huella multiplicada por los pisos. No \
                 incluye sótanos ni mezanines y no reemplaza el área oficial del catastro.",
            ),
            Note(
                "Cero pisos se trata como valor no válido para un bloque construido y se informa \
                 como fuera de rango.",
                "Un bloque construido no puede tener cero pisos. Ese valor se trata como un dato \
                 que falta.",
            ),
        ],
        max_radius_m: 1_500,
        id_limit: 30_000,
        map_field: "floors",
        breaks: &[1, 3, 6, 11, 21],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: None,
    }
}

fn crash_fields() -> Vec<Field> {
    const DAY: &str = "FECHA_OCURRENCIA_ACC";
    let category = |source: &str, name: &str, label: &str, categories| {
        Field::new(source, name, Meaning::Category, Stored::Text, label).categories(categories)
    };
    vec![
        Field::new("FORMULARIO", "form_id", Meaning::Code, Stored::Text, "Formulario IPAT"),
        Field::new(DAY, "occurred_on", Meaning::Date, Stored::Date, "Fecha"),
        Field::new("ANO_OCURRENCIA_ACC", "year", Meaning::Measure, Stored::Small, "Año")
            .range(2000, 2100)
            .drawn(),
        Field::new(DAY, "weekday", Meaning::Category, Stored::Small, "Día de la semana")
            .categories(WEEKDAYS)
            .derived(Derived::Weekday),
        Field::new(DAY, "year_month", Meaning::Code, Stored::Text, "Mes").derived(Derived::Month),
        Field::new("HORA_OCURRENCIA_ACC", "hour", Meaning::Hour, Stored::Small, "Hora")
            .unit("hora")
            .range(0, 23)
            .derived(Derived::Hour)
            .drawn(),
        category("GRAVEDAD", "severity", "Gravedad", SEVERITY).drawn(),
        category("CLASE_ACC", "crash_class", "Clase", CRASH_CLASS).drawn(),
        Field::new("LOCALIDAD", "locality", Meaning::Code, Stored::Text, "Localidad"),
    ]
}

pub(super) fn crashes() -> Layer {
    Layer {
        id: "bogota-crashes".into(),
        city: BOGOTA,
        theme: Theme::RoadSafety,
        reading: Reading::Events,
        title: "Siniestros viales · SIMUR Bogotá".into(),
        name: "Siniestros viales".into(),
        description: "Siniestros viales registrados por la Secretaría Distrital de Movilidad \
            (SIGAT/SIMUR), un registro por formulario IPAT, con fecha, hora, gravedad y clase. \
            Fuente actualizada diariamente."
            .into(),
        about: "Los siniestros viales que registra la Secretaría Distrital de Movilidad, con \
            fecha, hora, gravedad y clase. La fuente se actualiza todos los días."
            .into(),
        points: true,
        source: Source {
            service_url: "https://sig.simur.gov.co/arcgis/rest/services/Accidentalidad/\
                WSAcidentalidad_Publico/FeatureServer/0"
                .into(),
            scope_filter: "ANO_OCURRENCIA_ACC >= 2015".into(),
            title: "Siniestro (WSAcidentalidad_Publico)".into(),
            publisher: "Secretaría Distrital de Movilidad · SIMUR",
            landing_page: "https://datos.movilidadbogota.gov.co/",
            terms_url: None,
            content_period: "Siniestros registrados desde 2015, con actualización diaria",
            content_date: None,
            host_policy: "geo_simur",
            page_size: 2_000,
            offset_m: None,
        },
        fields: crash_fields(),
        tile_layer: "events",
        zooms: &[14],
        notes: vec![
            Note(
                "Los conteos son registros de siniestros (un formulario IPAT por siniestro), no \
                 víctimas ni riesgo; cada hexágono H3 suma los siniestros cuyo punto cae en él.",
                "Se cuentan siniestros, uno por cada informe policial. No son víctimas ni miden \
                 el riesgo. De lejos, cada hexágono suma los siniestros que caen en él.",
            ),
            Note(
                "Desde 2023 los siniestros con solo daños casi no se registran (12.557 en 2022 \
                 frente a 1.115 en 2023). Para comparar años use solo siniestros con heridos o \
                 muertos.",
                "Desde 2023 casi no se registran los siniestros con solo daños. Fueron 12.557 en \
                 2022 y 1.115 en 2023. Para comparar años, usa solo los que dejaron heridos o \
                 muertos.",
            ),
            Note(
                "La ubicación es la publicada por la Secretaría de Movilidad; no se corrige ni se \
                 desplaza. La fuente no declara licencia en su servicio: consulte condiciones \
                 antes de redistribuir.",
                "La ubicación es la que publica la Secretaría de Movilidad, sin corregirla ni \
                 moverla. La fuente no dice bajo qué licencia la publica. Pregunta por las \
                 condiciones antes de volver a publicar estos datos.",
            ),
        ],
        max_radius_m: 3_000,
        id_limit: 0,
        map_field: "severity",
        breaks: &[],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: None,
    }
}

pub(super) fn facilities() -> Layer {
    let text = |source: &str, name: &str, meaning, label: &str| {
        Field::new(source, name, meaning, Stored::Text, label)
    };
    Layer {
        id: "bogota-facilities-2025".into(),
        city: BOGOTA,
        theme: Theme::Facilities,
        reading: Reading::Sites,
        title: "Equipamientos · DANE 2025".into(),
        name: "Equipamientos".into(),
        description: "Equipamientos (educación, salud, culto, recreación, administración, \
            seguridad y otros) identificados en la cartografía del Marco Geoestadístico Nacional \
            2025."
            .into(),
        about: "Colegios, centros de salud, parques, lugares de culto, sedes públicas y otros \
            sitios que el DANE identifica en su cartografía de 2025."
            .into(),
        points: true,
        source: Source {
            service_url: "https://geoportal.dane.gov.co/mparcgis/rest/services/Equipamientos/\
                Serv_Equipamientos_MGN_2025/FeatureServer/1"
                .into(),
            scope_filter: format!("mpio_cdpmp='{}'", BOGOTA.divipola),
            title: "Equipamientos MGN 2025".into(),
            publisher: "DANE",
            landing_page: DANE_PAGE,
            terms_url: Some(DANE_TERMS),
            content_period: "Marco Geoestadístico Nacional 2025",
            content_date: NaiveDate::from_ymd_opt(2025, 12, 31),
            host_policy: "geo_dane_geoportal",
            page_size: 2_000,
            offset_m: None,
        },
        fields: vec![
            text("utop_texto", "name", Meaning::Code, "Nombre"),
            text("ngrup", "group", Meaning::Category, "Grupo").drawn(),
            text("nsubgrup", "subgroup", Meaning::Category, "Subgrupo"),
            text("nitem", "item", Meaning::Code, "Tipo"),
        ],
        tile_layer: "sites",
        zooms: &[12],
        notes: vec![
            Note(
                "Un equipamiento entra en la selección cuando su punto está dentro del círculo.",
                "Un sitio cuenta cuando su punto está dentro del círculo.",
            ),
            Note(
                "Es un símbolo cartográfico de la edición 2025; no confirma operación, capacidad \
                 ni horario del establecimiento.",
                "Es un símbolo de la cartografía de 2025. No confirma que el sitio esté abierto, \
                 cuánta gente atiende ni en qué horario.",
            ),
        ],
        max_radius_m: 5_000,
        id_limit: 10_000,
        map_field: "group",
        breaks: &[],
        zone_category: None,
        zone_value: None,
        value_edges: &[],
        precedence: &[],
        table: None,
    }
}
