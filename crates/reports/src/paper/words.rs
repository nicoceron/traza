//! Names for the fields and codes of a stored record, for the parts nobody drew by hand.

use std::borrow::Cow;

use serde_json::{Map, Value};
use traza_cases::{
    assessment::{AssessmentKind, CertificateKind, Conclusion, Coverage},
    buyer::{Channel, Phase},
    relationship::{Relation, RelationReview},
    work::{
        Disposition, Execution, Identity, Offering, Outcome, Processing, Provenance, Review,
        ShortlistStatus, Stage, TaskStatus,
    },
};
use traza_kit::{At, fmt, time};

/// How a field reads. Unknown ones keep their own name without its underscores.
pub fn label(field: &str) -> Cow<'_, str> {
    let known = match field {
        "question" => "Pregunta",
        "jurisdiction" => "País",
        "relationship" => "Relación",
        "activity" => "Actividad",
        "geography" => "Dónde",
        "as_of" => "Fecha de corte",
        "offering_kind" => "Qué se ofrece",
        "commercial_context" => "A quién se le vende",
        "buyer_channel" => "Comprador",
        "buyer_industry" => "Industria del comprador",
        "specification" => "Especificación",
        "policy_name" => "Política",
        "policy_version" => "Versión de la política",
        "disposition" => "Decisión",
        "rationale" => "Razón",
        "alternatives" => "Otras opciones",
        "option" => "Opción",
        "rejected_reason" => "Por qué se descartó",
        "conditions" => "Condiciones",
        "expires_on" | "valid_until" => "Vigente hasta",
        "valid_from" => "Vigente desde",
        "owner" => "Responsable",
        "note" => "Notas",
        "status" => "Estado",
        "candidates" => "Proveedores",
        "candidates_withheld" => "Entradas que coinciden y se quedan en el caso",
        "complete_sha256" => "Huella de la comparación completa",
        "evidence_id" | "evidence_ids" => "Evidencia",
        "identity" => "Identidad",
        "identity_receipt" => "Soporte de la identidad",
        "capability" => "Capacidad",
        "capability_receipt" => "Soporte de la capacidad",
        "operating_site" => "Sede",
        "certificate_holder" => "Titular del certificado",
        "certificate_scope" => "Alcance del certificado",
        "certificate_expiry" => "Vence el certificado",
        "certificate_receipt" => "Soporte del certificado",
        "delivery_evidence" => "Pruebas de entrega",
        "unknowns" | "missing_evidence" => "Lo que falta por saber",
        "quote" => "Cotización",
        "selected_id" => "Proveedor elegido",
        "receipt" => "Soporte",
        "currency" => "Moneda",
        "quantity" => "Cantidad",
        "unit" => "Unidad",
        "total" => "Total",
        "tax_basis" => "Impuestos",
        "delivery_basis" => "Entrega",
        "incoterm" => "Incoterm",
        "quoted_on" => "Cotizado el",
        "check_id" => "Verificación",
        "label" | "name" => "Nombre",
        "required" => "Obligatoria",
        "execution" => "Consulta",
        "outcome" => "Resultado",
        "provenance" => "Origen",
        "processing" => "Cómo se obtuvo",
        "review" => "Revisión",
        "task_id" => "Tarea",
        "title" => "Título",
        "due_date" => "Fecha límite",
        "fit_reasons" => "Por qué encaja",
        "exclusions" => "Qué queda por fuera",
        "next_action" => "Siguiente paso",
        "win_receipt" => "Soporte del resultado",
        "requirement" => "Requisito",
        "conclusion" => "Conclusión",
        "citations" => "Citas",
        "certificate" => "Certificado",
        "assessed_by" => "Evaluó",
        "assessed_at" => "Fecha de la evaluación",
        "issuer" => "Quién lo emite",
        "holder" => "Titular",
        "site" => "Sede certificada",
        "product" => "Producto",
        "document_kind" | "kind" => "Tipo",
        "source_identity" => "Fuente",
        "source_revision" => "Versión de la fuente",
        "city" | "municipality" => "Ciudad",
        "department" => "Departamento",
        "tax_id" | "nit" => "NIT",
        "check" => "Respuesta",
        "checked_at" | "observed_at" => "Leído el",
        "source_updated_at" => "Fecha de la lista",
        "records" => "Registros comparados",
        "similar" => "Nombres parecidos",
        "address" => "Dirección",
        "country" => "País",
        "date" => "Fecha",
        "year" => "Año",
        "sample" => "De ejemplo",
        "period" => "Periodo",
        "population" => "Población",
        "value" => "Valor",
        "limitations" => "Límites",
        "items" => "Datos",
        "description" => "Descripción",
        _ => "",
    };
    if !known.is_empty() {
        return known.into();
    }
    let plain = field.replace(['_', '-'], " ");
    let mut letters = plain.chars();
    let first = letters.next().map(|letter| letter.to_uppercase().to_string());
    format!("{}{}", first.unwrap_or_default(), letters.as_str()).into()
}

/// What an official list answered.
fn list(code: &str) -> Option<&'static str> {
    match code {
        "matched" => Some("Hay un nombre igual o parecido"),
        "no_name_candidate" => Some("Ningún nombre coincide"),
        "partial" => Some("Respondió solo una parte"),
        "unavailable" | "failed" => Some("No respondió"),
        _ => None,
    }
}

/// The words of a stored code, looked up by the field that holds it.
fn word(field: &str, code: &str) -> Option<&'static str> {
    match field {
        "status" => TaskStatus::parse(code)
            .map(TaskStatus::label)
            .or_else(|| Stage::parse(code).map(Stage::label))
            .or_else(|| ShortlistStatus::parse(code).map(ShortlistStatus::label))
            .or_else(|| list(code)),
        "disposition" => Disposition::parse(code).map(Disposition::label),
        "identity" => Identity::parse(code).map(Identity::label),
        "offering_kind" => Offering::parse(code).map(Offering::label),
        "buyer_channel" => Channel::parse(code).map(Channel::label),
        "execution" => Execution::parse(code).map(Execution::label),
        "outcome" => Outcome::parse(code).map(Outcome::label),
        "provenance" | "origin" => Provenance::parse(code).map(Provenance::label),
        "processing" => Processing::parse(code).map(Processing::label),
        "review" => Review::parse(code)
            .map(Review::label)
            .or_else(|| RelationReview::parse(code).map(RelationReview::label)),
        "conclusion" => Conclusion::parse(code).map(Conclusion::label),
        "coverage" => Coverage::parse(code).map(Coverage::label),
        "relation" => Relation::parse(code).map(Relation::label),
        "stage" => Phase::parse(code).map(Phase::label),
        "kind" | "document_kind" => AssessmentKind::parse(code)
            .map(AssessmentKind::label)
            .or_else(|| CertificateKind::parse(code).map(CertificateKind::label)),
        _ => None,
    }
}

/// Whether a value is a single one, instead of a list or a record.
pub fn flat(value: &Value) -> bool {
    !(value.is_array() || value.is_object())
}

/// One plain value, or nothing when it is empty or holds others.
pub fn plain(field: &str, value: &Value) -> Option<String> {
    match value {
        Value::String(text) if text.trim().is_empty() => None,
        Value::String(text) => Some(word(field, text).map_or_else(|| told(text), str::to_owned)),
        Value::Bool(value) => Some(if *value { "Sí" } else { "No" }.into()),
        Value::Number(number) => Some(match number.as_i64() {
            Some(year) if (1900..2100).contains(&year) => year.to_string(),
            Some(whole) => fmt::int(whole),
            None => {
                number.as_f64().map_or_else(|| number.to_string(), |value| fmt::float(value, 2))
            }
        }),
        _ => None,
    }
}

/// A text as a person would read it: dates in words, and a code nobody named without its marks.
fn told(text: &str) -> String {
    let code = text.contains('_') && text.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    if code { text.replace('_', " ").to_lowercase() } else { moment(text) }
}

/// A date, or a full instant, in words. Any other text stays as it is.
fn moment(text: &str) -> String {
    match At::parse(text) {
        Some(at) if text.contains('T') => time::moment(at),
        _ => day(text),
    }
}

/// A date in words when the text is exactly one.
pub fn day(text: &str) -> String {
    text.parse().map_or_else(|_| text.to_owned(), time::date)
}

/// A whole record as lines of text, for whoever reads the data file.
pub fn text(value: &Value) -> String {
    let empty = || "Sin registrar".to_owned();
    match value {
        Value::Object(fields) if fields.is_empty() => empty(),
        Value::Object(fields) => lines(fields),
        Value::Array(items) if items.is_empty() => empty(),
        Value::Array(items) => {
            let items = items.iter().enumerate();
            let items = items.map(|(index, item)| format!("{}. {}", index + 1, text(item)));
            items.collect::<Vec<_>>().join("\n\n")
        }
        other => plain("", other).unwrap_or_else(empty),
    }
}

fn lines(fields: &Map<String, Value>) -> String {
    let lines = fields.iter().map(|(name, value)| {
        let value = plain(name, value).unwrap_or_else(|| text(value));
        format!("{}: {value}", label(name))
    });
    lines.collect::<Vec<_>>().join("\n")
}
