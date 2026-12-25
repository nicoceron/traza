//! The parts a report is made of. Each one can be shown or covered whole.

use serde::{Deserialize, Serialize};
use serde_json::Value;
use traza_cases::work::{Evidence, EvidenceKind};
use traza_kit::{Error, Result, digest, text::excerpt};

use super::{
    CASE, COVERED,
    input::{self, Input},
};

/// More parts than any case can have.
const MOST: usize = 100;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Field {
    pub field_id: String,
    pub label: String,
    pub value: Value,
    pub context: String,
}

impl Field {
    fn new(id: impl Into<String>, label: &str, value: &Value, context: &str) -> Self {
        Self {
            field_id: id.into(),
            label: label.into(),
            value: value.clone(),
            context: context.into(),
        }
    }

    /// What a person calls this part. Reports of the earlier application keep a code as the
    /// label of some evidence.
    pub fn name(&self) -> String {
        let coded = || EvidenceKind::parse(&self.label).map(|kind| kind.label().to_owned());
        let title = self.evidence().map(|item| item.title()).or_else(coded);
        title.unwrap_or_else(|| self.label.clone())
    }

    pub fn evidence(&self) -> Option<Evidence> {
        self.field_id.strip_prefix("evidence:")?;
        serde_json::from_value(self.value.clone()).ok()
    }
}

const PLAIN: &str = "Sale tal como está en el informe original.";

fn scope(name: &str) -> Option<&'static str> {
    Some(match name {
        "question" => "Pregunta",
        "jurisdiction" => "País",
        "relationship" => "Relación con la empresa",
        "activity" => "Actividad",
        "geography" => "Dónde",
        "as_of" => "Fecha de corte",
        "offering_kind" => "Si son bienes o servicios",
        "specification" => "Especificación",
        "policy_name" => "Nombre de la política",
        "policy_version" => "Versión de la política",
        "commercial_context" => "A quién se le vende",
        _ => return None,
    })
}

/// Sections that hold a single record and are covered whole.
const GROUPS: [(&str, &str, &str); 5] = [
    (input::DEAL, "qualification", "En qué va la oportunidad"),
    (input::SUPPLIERS, "shortlist", "Proveedores y cotizaciones"),
    (input::RENEWALS, "renewal_reviews", "Contratos que podrían repetirse"),
    (input::ASSESSMENTS, "commercial_assessments", "Evaluaciones con citas"),
    (input::RELATIONS, "relationship_assertions", "Relaciones registradas"),
];

/// Every part of a report, in a stable order. A file that does not have the known shape is
/// refused instead of guessed.
pub fn of(input: &Input) -> Result<Vec<Field>> {
    let mut fields = match (input.template_code.as_str(), input.template_version) {
        (CASE, 1) => original(input).ok_or_else(damaged)?,
        (COVERED, 1) => return chosen(input).ok_or_else(damaged),
        _ => {
            return Err(Error::invalid(
                "REPORT_VIEW_UNSUPPORTED",
                "Este informe se hizo con un formato que esta versión no sabe mostrar.",
            ));
        }
    };
    fields.sort_by(|a, b| a.field_id.cmp(&b.field_id));
    let repeated = fields.windows(2).any(|pair| pair[0].field_id == pair[1].field_id);
    if repeated || fields.len() > MOST { Err(damaged()) } else { Ok(fields) }
}

fn chosen(input: &Input) -> Option<Vec<Field>> {
    let entries = input.sections.iter().flat_map(|section| &section.entries);
    let fields = entries.map(|entry| {
        let field: Field = serde_json::from_value(entry.record.clone()).ok()?;
        Some(Field { value: input::without_entries(field.value), ..field })
    });
    fields.collect()
}

fn original(input: &Input) -> Option<Vec<Field>> {
    let (first, second) = (input.sections.first()?, input.sections.get(1)?);
    if first.title != input::DECISION || second.title != input::CHECKS {
        return None;
    }
    let [limits, decision, custody] = first.entries.as_slice() else { return None };
    let [checks, tasks] = second.entries.as_slice() else { return None };
    let mut fields = Vec::new();
    for (name, value) in limits.record.as_object()? {
        fields.push(Field::new(format!("scope.{name}"), scope(name)?, value, PLAIN));
    }
    fields.extend([
        Field::new(
            "decision",
            "Decisión",
            &decision.record,
            "Sale completa, con su razón, las condiciones, la vigencia y las opciones descartadas.",
        ),
        Field::new("owner", "Responsable del caso", custody.record.get("owner")?, PLAIN),
        Field::new("note", "Notas del caso", custody.record.get("note")?, PLAIN),
        Field::new(
            "checks",
            "Verificaciones",
            &checks.record,
            "Salen todas, con su resultado, quién las revisó y el soporte que escribieron.",
        ),
        Field::new("tasks", "Tareas", &tasks.record, "Salen todas, con sus responsables."),
    ]);
    let mut kept = None;
    for section in &input.sections[2..] {
        if section.title == input::EVIDENCE {
            if kept.replace(section).is_some() {
                return None;
            }
        } else if let Some((_, id, label)) = GROUPS.iter().find(|group| group.0 == section.title) {
            let [entry] = section.entries.as_slice() else { return None };
            fields.push(Field::new(*id, label, &entry.record, "Sale completo."));
        }
    }
    for entry in &kept?.entries {
        let record = entry.record.as_object()?;
        let intact = record.get("payload").is_some_and(|payload| {
            record.get("sha256").and_then(Value::as_str) == Some(digest(payload).as_str())
        });
        if !intact {
            return None;
        }
        let own = record.get("kind").is_some_and(|kind| kind == EvidenceKind::PrivateList.as_str());
        fields.push(Field::new(
            format!("evidence:{}", record.get("evidence_id")?.as_str()?),
            &excerpt(&entry.label, 300),
            // Reports of the earlier application still hold the entries that matched.
            &input::without_entries(entry.record.clone()),
            if own {
                "Dice con qué lista se comparó y qué resultó. Las entradas se quedan en el caso."
            } else {
                "Sale la evidencia completa, con su fuente y su fecha."
            },
        ));
    }
    Some(fields)
}

fn damaged() -> Error {
    Error::integrity(
        "REPORT_VIEW_STRUCTURE_INVALID",
        "El archivo de datos de este informe no tiene la forma esperada.",
    )
}
