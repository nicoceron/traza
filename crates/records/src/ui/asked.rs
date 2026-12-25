//! What the other company sees of a form: each question with its control, each document with its
//! instructions. The rehearsal of a form shows the same pieces, so it cannot differ.

use traza_kit::error::explain;
use traza_web::{
    Html, ToHtml, html,
    ui::{self, Choice, Field, Tone},
};

use super::parties;
use crate::{
    inspect::Media,
    ownership::Table,
    template::{AnswerKind, Asked, Content, Requirements, Wanted},
};

/// Longest list of options shown at once. Longer ones fold into a menu.
const AT_ONCE: usize = 5;

/// Name of the control of a question. The prefix keeps it apart from the fields of the page.
pub(super) fn name(field: &str) -> String {
    format!("q-{field}")
}

/// One question with what was answered and what is wrong with it.
pub(super) fn question(asked: &Asked, value: &str, problem: Option<&str>) -> Html {
    let name = name(&asked.field_id);
    let wrong = problem.map(|code| match (code, asked.kind) {
        ("FIELD_REQUIRED", AnswerKind::Choice) => "Elige una opción.",
        _ => explain(code).unwrap_or("Revisa esta respuesta."),
    });
    let finish = |field: Field| {
        let field = if asked.help.is_empty() { field } else { field.hint(&*asked.help) };
        let field = field.value(value).wrong(wrong);
        if asked.required { field.to_html() } else { field.optional().to_html() }
    };
    let control = match asked.kind {
        AnswerKind::Text | AnswerKind::Identifier => {
            finish(ui::text(&name, &asked.label).max(asked.max_length))
        }
        AnswerKind::LongText => finish(ui::textarea(&name, &asked.label).max(asked.max_length)),
        AnswerKind::Number => finish(ui::decimal(&name, &asked.label).max(asked.max_length)),
        AnswerKind::Date => finish(ui::date(&name, &asked.label)),
        AnswerKind::Choice if asked.choices.len() > AT_ONCE => {
            let choices = asked.choices.iter().map(|choice| Choice::new(&**choice, &**choice));
            finish(ui::select(&name, &asked.label, choices.collect()))
        }
        AnswerKind::Choice => options(asked, &name, value, wrong),
    };
    html! { div id=(name) { (control) } }
}

fn options(asked: &Asked, name: &str, value: &str, wrong: Option<&str>) -> Html {
    let first = asked.choices.first().map(|choice| &**choice);
    let option = |shown: &str, chosen: &str| {
        let invalid = (wrong.is_some() && first == Some(chosen)).then_some("true");
        html! {
            label.option {
                input type="radio" name=(name) value=(chosen) checked[value == chosen]
                    aria-invalid=[invalid];
                span { (shown) }
            }
        }
    };
    html! {
        fieldset {
            legend { (asked.label) @if !asked.required { span.muted { " (opcional)" } } }
            @if !asked.help.is_empty() { p.hint { (asked.help) } }
            div.options {
                @for choice in &asked.choices { (option(choice, choice)) }
                // A chosen option cannot be taken back otherwise.
                @if !asked.required { (option("Prefiero no responder", "")) }
            }
            @if let Some(text) = wrong { p.error { (text) } }
        }
    }
}

/// `Se recibe PDF o foto en JPEG o PNG, de hasta 10 MB.` The size never breaks in two lines.
pub(super) fn rules(wanted: &Wanted) -> String {
    let kinds = Media::names(&wanted.accepted_media_types);
    match wanted.max_files {
        1 => format!("Se recibe {kinds}, de hasta 10\u{a0}MB."),
        many => {
            format!("Se reciben hasta {many} archivos ({kinds}), de hasta 10\u{a0}MB cada uno.")
        }
    }
}

/// Everything a form shows for a case, without anything that sends it.
pub(super) fn rehearsal(content: &Content, asked: &Requirements) -> Html {
    let left_out: Vec<_> = content
        .fields
        .iter()
        .filter(|field| asked.excluded_field_ids.contains(&field.field_id))
        .map(|field| &field.label)
        .chain(
            content
                .documents
                .iter()
                .filter(|paper| asked.excluded_document_keys.contains(&paper.document_key))
                .map(|paper| &paper.label),
        )
        .collect();
    html! {
        div.stack {
            @if asked.is_empty() {
                (ui::note(Tone::Warn, "Con estos datos no se pide nada",
                    "Todo lo que hay en el formulario depende de otra relación, otro lugar u otra actividad."))
            }
            @if !left_out.is_empty() {
                section {
                    h2 { "Lo que no se pide en este caso" }
                    ul { @for label in &left_out { li { (label) } } }
                }
            }
            (terms(&content.purpose_notice, &content.retention_notice))
            @if !asked.fields.is_empty() {
                section {
                    h2 { "Preguntas" }
                    div.fields { @for field in &asked.fields { (question(field, "", None)) } }
                }
            }
            @if asked.request_ownership {
                section {
                    h2 { "Dueños" }
                    div.fields {
                        (as_of(None))
                        (parties::editor(&Table::default()))
                    }
                }
            }
            @if !asked.documents.is_empty() {
                section {
                    h2 { "Documentos" }
                    @for paper in &asked.documents {
                        div {
                            h3 { (paper.label) @if !paper.required { span.muted { " (opcional)" } } }
                            @if !paper.description.is_empty() { p { (paper.description) } }
                            p.muted { (rules(paper)) }
                        }
                    }
                }
            }
            section {
                h2 { "Firma" }
                p { "Quien responde escribe su nombre y su cargo, y acepta este texto." }
                blockquote { (content.attestation_text) }
            }
        }
    }
}

/// The date a list of owners is true for.
pub(super) fn as_of(value: Option<chrono::NaiveDate>) -> Field {
    ui::date("as_of", "A qué fecha son estos los dueños")
        .maybe(value)
        .between(None::<chrono::NaiveDate>, Some(traza_kit::time::today()))
}

/// Why the information is asked for and how long it is kept, before anything is written.
pub(super) fn terms(purpose: &str, retention: &str) -> Html {
    html! {
        section {
            h2 { "Qué se hará con lo que envíes" }
            p style="white-space:pre-line" { (purpose) }
            p style="white-space:pre-line" { (retention) }
        }
    }
}
