//! How the state of a case reads: words and map symbols.

use chrono::NaiveDate;
use traza_kit::{fmt, time};
use traza_web::{
    Html, html,
    ui::{self, Line, Mark},
};

use crate::{
    Cases,
    assessment::Status,
    folder::CaseStatus,
    library::State,
    policy::Collection,
    relationship::RelationReview,
    work::{
        Disposition, Execution, Identity, Outcome, Provenance, Review, ReviewCheck, Revision,
        ShortlistStatus, Stage,
    },
};

pub fn stage(value: Stage) -> Html {
    let mark = match value {
        Stage::Discovered => Mark::Open,
        Stage::Triage | Stage::Qualified | Stage::Pursuing => Mark::Half,
        Stage::Won => Mark::Full,
        Stage::NeedsInformation => Mark::Due,
        Stage::Lost | Stage::Closed | Stage::NotRelevant => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

pub fn shortlist(value: ShortlistStatus) -> Html {
    let mark = match value {
        ShortlistStatus::Draft => Mark::Open,
        ShortlistStatus::EvidenceRequested | ShortlistStatus::Comparable => Mark::Half,
        ShortlistStatus::Selected => Mark::Full,
        ShortlistStatus::Closed => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

pub fn disposition(value: Disposition) -> Html {
    let mark = match value {
        Disposition::Pending => Mark::Open,
        Disposition::Conditional => Mark::Half,
        Disposition::Approved => Mark::Full,
        Disposition::NeedsInformation | Disposition::Expired => Mark::Due,
        Disposition::Declined => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

pub fn folder(value: CaseStatus) -> Html {
    let mark = match value {
        CaseStatus::Open => Mark::Open,
        CaseStatus::OnHold => Mark::Half,
        CaseStatus::Closed => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

/// Where a case stands, by what its kind tracks.
pub fn state(value: State) -> Html {
    match value {
        State::Decision(value) => disposition(value),
        State::Deal(value) => stage(value),
        State::Quotes(value) => shortlist(value),
        State::Folder(value) => folder(value),
    }
}

pub fn status(work: &Revision) -> Html {
    state(State::of(work))
}

/// What the checks of a case still wait for.
pub fn waits(missing: i64, stale: i64, findings: i64) -> Html {
    let due = |count: i64, one: &str, many: &str| {
        html! { @if count > 0 { (ui::mark(Mark::Due, &fmt::count(count, one, many))) } }
    };
    html! {
        (due(missing, "verificación sin evidencia", "verificaciones sin evidencia"))
        (due(stale, "evidencia vencida", "evidencias vencidas"))
        (due(findings, "posible coincidencia", "posibles coincidencias"))
    }
}

pub fn review(value: Review) -> Html {
    let mark = match value {
        Review::Unreviewed => Mark::Open,
        Review::Accepted => Mark::Full,
        Review::RejectedMatch => Mark::Stop,
        Review::Escalated => Mark::Half,
        Review::NeedsInformation => Mark::Due,
    };
    ui::mark(mark, value.label())
}

pub fn relation(value: RelationReview) -> Html {
    let mark = match value {
        RelationReview::Proposed => Mark::Open,
        RelationReview::Accepted => Mark::Full,
        RelationReview::Disputed => Mark::Due,
        RelationReview::Rejected | RelationReview::Withdrawn => Mark::Stop,
    };
    ui::mark(mark, value.label())
}

/// How well a check is supported.
pub fn support(check: &ReviewCheck) -> Html {
    let line = if check.review.settled() {
        Line::Verified
    } else if matches!(check.execution, Execution::Failed) || check.outcome == Outcome::Unavailable
    {
        Line::Missing
    } else if check.open_finding() {
        Line::Review
    } else if check.outcome == Outcome::NotApplicable {
        Line::Excluded
    } else if check.provenance == Provenance::Official {
        Line::Rule
    } else {
        Line::Review
    };
    ui::line_with(line, check.outcome.label())
}

pub fn identity(value: Identity) -> Html {
    let line = match value {
        Identity::Observed => Line::Literal,
        Identity::Unresolved => Line::Review,
        Identity::Corroborated => Line::Verified,
        Identity::Disputed => Line::Missing,
    };
    ui::line_with(line, value.label())
}

pub fn assessment(value: Status) -> Html {
    let line = match value {
        Status::Current => Line::Verified,
        Status::Contradicted | Status::IssuerOnly => Line::Excluded,
        Status::EvidenceUnavailable => Line::Missing,
        _ => Line::Review,
    };
    ui::line_with(line, value.label())
}

pub fn deadline(day: NaiveDate) -> Html {
    let today = time::today();
    let mark = if day <= today { Mark::Due } else { Mark::Open };
    html! { span title=(time::date(day)) { (ui::mark(mark, &time::due(day, today))) } }
}

/// Why a decision or a review went back to pending.
pub fn reopened(code: &str) -> &'static str {
    match code {
        "REVIEW_SCOPE_OR_CHECKS_CHANGED" => "Cambió el alcance o una verificación",
        "COMMERCIAL_SCOPE_CHANGED" => "Cambió el alcance comercial",
        "COMMERCIAL_ASSESSMENT_CHANGED" => "Cambió una evaluación con cita",
        "PUBLISHED_POLICY_APPLIED" => "Se aplicó una política",
        "RELATIONSHIP_BASIS_CHANGED" | "RELATIONSHIP_ASSERTION_CHANGED" => "Cambió una relación",
        "ESCALATION_MATERIAL_CHANGED" | "CHECK_REVIEW_ESCALATION_CHANGED" => {
            "Cambió una revisión escalada"
        }
        "SOURCE_EVIDENCE_CHANGED" => "Cambió la respuesta de una fuente",
        "DIRECTORY_OBSERVATION_CHANGED" => "Cambió el registro de la empresa en el directorio",
        "RENEWAL_REVIEW_CHANGED" => "Cambió la revisión de renovación",
        "DECISION_EXPIRED" => "La decisión llegó a su fecha de vencimiento",
        _ => "Cambió algo que la decisión tenía en cuenta",
    }
}

/// Something an approval still needs: what to say and the tab where it is solved.
pub fn gap(cases: &Cases, work: &Revision, code: &str) -> (String, &'static str) {
    let policy = crate::policy::pinned(&work.evidence).ok().flatten();
    let rule = |id: &str| policy.as_ref().and_then(|policy| policy.rule(id));
    let label = |id: &str| {
        let check = work.content.find_check(id).map(|check| check.label.to_string());
        check.or_else(|| rule(id).map(|rule| rule.label.to_string()))
    };
    if let Some(id) = code.strip_prefix("POLICY_EVIDENCE_REQUIRED:") {
        let name = label(id).unwrap_or_else(|| "una verificación obligatoria".into());
        // What a person checks rests on a document that someone else accepted.
        return if rule(id).is_some_and(|rule| rule.collection == Collection::Manual) {
            (format!("Falta un documento aceptado y vigente para {name}"), "documentos")
        } else {
            (format!("Falta evidencia vigente en {name}"), "verificaciones")
        };
    }
    if code.starts_with("RELATIONSHIP_REVIEW_REQUIRED:") {
        return ("Falta revisar una relación registrada".into(), "relaciones");
    }
    match code {
        "REVIEW_CONTEXT_INCOMPLETE" => {
            ("Completa la relación, la actividad y la política del caso".into(), "")
        }
        "REQUIRED_CHECK_POLICY_MISSING" => {
            ("Ninguna verificación es obligatoria todavía".into(), "verificaciones")
        }
        "PUBLISHED_POLICY_REQUIRED" => ("Aplica una política publicada".into(), "verificaciones"),
        code => match (cases.explain(code), label(code)) {
            (Some(text), _) => (text, "verificaciones"),
            (None, Some(name)) => (format!("Resuelve la verificación {name}"), "verificaciones"),
            (None, None) => {
                tracing::warn!(code, "gap without words");
                ("Queda un requisito pendiente en las verificaciones".into(), "verificaciones")
            }
        },
    }
}

/// Why quotes cannot be compared.
pub fn quotes(code: &str) -> &'static str {
    match code {
        "AT_LEAST_TWO_QUOTES_REQUIRED" => "Hacen falta al menos dos cotizaciones.",
        "QUOTE_MISSING" => "Falta la cotización de algún proveedor.",
        "QUOTE_OUTSIDE_VALIDITY" => "Alguna cotización no está vigente en la fecha del caso.",
        _ => {
            "Las cotizaciones no usan la misma moneda, cantidad, unidad, impuestos o entrega. Traza no las convierte."
        }
    }
}
