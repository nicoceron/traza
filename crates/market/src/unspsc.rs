//! Names of the product classes that public purchases use (UNSPSC).
//!
//! Contracts carry only the code, such as `V1.44121600`. The first two digits are the segment,
//! four are the family.

use std::fmt;

const SEGMENTS: [(&str, &str); 56] = [
    ("10", "Plantas, animales y sus insumos"),
    ("11", "Minerales, textiles y materiales vegetales o animales"),
    ("12", "Productos químicos y gases"),
    ("13", "Resinas, cauchos, espumas y películas"),
    ("14", "Papel y productos de papel"),
    ("15", "Combustibles y lubricantes"),
    ("20", "Maquinaria de minería y perforación"),
    ("21", "Maquinaria de agricultura, pesca y bosques"),
    ("22", "Maquinaria de construcción"),
    ("23", "Maquinaria industrial"),
    ("24", "Equipos para mover y almacenar materiales"),
    ("25", "Vehículos y sus repuestos"),
    ("26", "Equipos de generación y distribución de energía"),
    ("27", "Herramientas y maquinaria general"),
    ("30", "Materiales y componentes de construcción"),
    ("31", "Componentes de manufactura"),
    ("32", "Componentes electrónicos"),
    ("39", "Iluminación y materiales eléctricos"),
    ("40", "Aire acondicionado, bombas, tuberías y filtros"),
    ("41", "Equipos de laboratorio y medición"),
    ("42", "Equipos e insumos médicos"),
    ("43", "Tecnología y telecomunicaciones"),
    ("44", "Equipos y útiles de oficina"),
    ("45", "Impresión, fotografía y audiovisuales"),
    ("46", "Seguridad, defensa y protección"),
    ("47", "Limpieza y aseo"),
    ("48", "Equipos para restaurantes, comercio y servicios"),
    ("49", "Deporte y recreación"),
    ("50", "Alimentos y bebidas"),
    ("51", "Medicamentos"),
    ("52", "Artículos para el hogar"),
    ("53", "Ropa, calzado y cuidado personal"),
    ("54", "Relojería y joyería"),
    ("55", "Libros, publicaciones y señales"),
    ("56", "Muebles"),
    ("60", "Material educativo, arte, juegos e instrumentos musicales"),
    ("70", "Servicios agrícolas, pesqueros y forestales"),
    ("71", "Servicios de minería, petróleo y gas"),
    ("72", "Construcción y mantenimiento"),
    ("73", "Servicios de producción industrial"),
    ("76", "Limpieza y manejo de residuos"),
    ("77", "Servicios ambientales"),
    ("78", "Transporte, almacenamiento y correo"),
    ("80", "Gestión, asesorías y servicios administrativos"),
    ("81", "Ingeniería, investigación y servicios de tecnología"),
    ("82", "Publicidad, diseño, artes gráficas y edición"),
    ("83", "Servicios públicos"),
    ("84", "Servicios financieros y seguros"),
    ("85", "Servicios de salud"),
    ("86", "Educación y formación"),
    ("90", "Alimentación, alojamiento, viajes y eventos"),
    ("91", "Servicios personales y domésticos"),
    ("92", "Vigilancia y seguridad"),
    ("93", "Asuntos políticos y cívicos"),
    ("94", "Asociaciones y clubes"),
    ("95", "Terrenos y edificios"),
];

/// Families that appear most in public purchases of supplies, works and services.
const FAMILIES: [(&str, &str); 28] = [
    ("1411", "Productos de papel"),
    ("4110", "Equipos de laboratorio"),
    ("4214", "Insumos para el cuidado de pacientes"),
    ("4321", "Computadores y accesorios"),
    ("4323", "Software"),
    ("4410", "Máquinas y suministros de oficina"),
    ("4411", "Accesorios de oficina y escritorio"),
    ("4412", "Útiles de oficina"),
    ("4713", "Elementos de aseo"),
    ("5020", "Bebidas"),
    ("5019", "Alimentos preparados"),
    ("5110", "Medicamentos antiinfecciosos"),
    ("5310", "Ropa"),
    ("5610", "Muebles"),
    ("6010", "Material didáctico"),
    ("7210", "Mantenimiento y reparación de construcciones"),
    ("7211", "Construcción de vivienda"),
    ("7212", "Construcción de edificios no residenciales"),
    ("7214", "Obras de infraestructura pesada"),
    ("7215", "Trabajos especializados de construcción"),
    ("7611", "Servicios de aseo"),
    ("7811", "Transporte de pasajeros"),
    ("8010", "Asesoría de gestión"),
    ("8011", "Servicios de personal"),
    ("8110", "Servicios de ingeniería"),
    ("8111", "Servicios informáticos"),
    ("9010", "Restaurantes y servicios de comida"),
    ("9212", "Vigilancia y guardas"),
];

/// The first digits of a class: two for a segment, up to eight for a product.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub struct Class(String);

impl Class {
    /// Reads `44`, `4412`, `44121600` or `V1.44121600`. Trailing pairs of zeros mean "any".
    pub fn parse(text: &str) -> Option<Self> {
        let text = text.trim();
        let digits = text.strip_prefix("V1.").or_else(|| text.strip_prefix("v1.")).unwrap_or(text);
        let valid = matches!(digits.len(), 2 | 4 | 6 | 8)
            && digits.bytes().all(|b| b.is_ascii_digit())
            && !digits.starts_with("00");
        let mut digits = valid.then(|| digits.to_owned())?;
        while digits.len() > 2 && digits.ends_with("00") {
            digits.truncate(digits.len() - 2);
        }
        Some(Self(digits))
    }

    pub fn digits(&self) -> &str {
        &self.0
    }

    pub fn segment(&self) -> &str {
        &self.0[..2]
    }

    /// The four-digit family, or the segment when that is all there is.
    #[must_use]
    pub fn family(&self) -> Self {
        Self(self.0[..self.0.len().min(4)].to_owned())
    }

    /// Plain name of the closest known class.
    pub fn name(&self) -> String {
        let find = |table: &[(&str, &'static str)], code: &str| {
            table.iter().find(|(known, _)| *known == code).map(|(_, name)| *name)
        };
        let segment = find(&SEGMENTS, self.segment());
        match (self.0.get(..4).and_then(|family| find(&FAMILIES, family)), segment) {
            (Some(family), _) => family.into(),
            (None, Some(segment)) => segment.into(),
            (None, None) => format!("Clase {}", self.0),
        }
    }
}

impl fmt::Display for Class {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

pub fn segments() -> impl Iterator<Item = (&'static str, &'static str)> {
    SEGMENTS.into_iter()
}
