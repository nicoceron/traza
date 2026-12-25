//! The keys that find the same thing in two tables. A NIT names one company in the whole country.
//! The number of a contract only means something inside the office that numbered it.

/// One key and what two tables share when both have it.
#[derive(Debug, PartialEq, Eq)]
pub struct Hub {
    pub id: &'static str,
    /// What the key names, in singular.
    pub label: &'static str,
    /// What two tables talk about when they share it.
    pub shares: &'static str,
    /// Whether the same value means the same thing in every office.
    pub national: bool,
}

const fn national(id: &'static str, label: &'static str, shares: &'static str) -> Hub {
    Hub { id, label, shares, national: true }
}

const fn own(id: &'static str, label: &'static str, shares: &'static str) -> Hub {
    Hub { id, label, shares, national: false }
}

/// From the one that tells most to the one that tells least.
pub const HUBS: &[Hub] = &[
    national("nit", "Empresa o entidad por NIT", "la misma empresa o entidad"),
    national("bpin", "Proyecto de inversión por código BPIN", "el mismo proyecto de inversión"),
    national("colegio", "Colegio por código DANE", "el mismo colegio"),
    national("prestador_salud", "Prestador de salud por código", "el mismo prestador de salud"),
    national("programa_academico", "Programa académico por código SNIES", "el mismo programa"),
    national("eps", "Aseguradora de salud por código", "la misma aseguradora"),
    own("contrato", "Contrato", "el mismo contrato"),
    own("proceso", "Proceso de compra", "el mismo proceso de compra"),
    own("entidad", "Entidad por su código", "la misma entidad"),
    own("titulo_minero", "Título minero", "el mismo título minero"),
    own("matricula_mercantil", "Matrícula mercantil", "la misma matrícula"),
    own("matricula_inmobiliaria", "Matrícula inmobiliaria", "el mismo inmueble"),
    own("expediente", "Expediente", "el mismo expediente"),
    own("predio", "Predio", "el mismo predio"),
    own("estacion", "Estación de medición", "la misma estación"),
    own("medicamento", "Medicamento por su registro", "el mismo medicamento"),
    own("producto", "Producto por su código", "el mismo producto"),
    own("radicado", "Radicado", "la misma solicitud"),
    own("tramite", "Trámite", "el mismo trámite"),
    national("centro_poblado", "Centro poblado por código DANE", "el mismo centro poblado"),
    national("municipio", "Municipio", "el mismo municipio"),
    national("ciiu", "Actividad económica por código CIIU", "la misma actividad económica"),
    national("unspsc", "Producto o servicio por código UNSPSC", "el mismo producto o servicio"),
    national("cie10", "Enfermedad por código CIE-10", "la misma enfermedad"),
    national("cups", "Procedimiento de salud por código CUPS", "el mismo procedimiento"),
    national("especie", "Especie por nombre científico", "la misma especie"),
    national("departamento", "Departamento", "el mismo departamento"),
    national("punto", "Punto en el mapa", "lugares cercanos"),
];

impl Hub {
    /// `del mismo contrato`, `de la misma empresa o entidad`.
    pub fn of_the_same(&self) -> String {
        self.shares
            .strip_prefix("el ")
            .map_or_else(|| format!("de {}", self.shares), |shares| format!("del {shares}"))
    }
}

pub fn hub(id: &str) -> Option<&'static Hub> {
    HUBS.iter().find(|hub| hub.id == id)
}
