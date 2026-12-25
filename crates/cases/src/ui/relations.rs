//! Links between the company of a case and others, each one supported by a document.

use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{Check, Digest, Error, List, Result, Str, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice, Tone},
};

use super::{Sheet, back, words};
use crate::{
    Cases,
    citation::{Citation, DocumentText},
    relationship::{
        Endpoint, EvidenceState, RecordRelationship, Relation, RelationReview, Relationship,
        RelationshipInterpretation, ReviewRelationship, Terms, WithdrawRelationship,
    },
    work::{EvidenceKind, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/relaciones", relations)
        .form("/cases/{case}/relaciones", record)
        .form("/cases/{case}/relaciones/{assertion}", review)
        .form("/cases/{case}/relaciones/{assertion}/retirar", withdraw)
}

async fn relations(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, view, quotes) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        let view = cases.relationships(tx, &sheet.work)?;
        let quotes = cases.quotes(tx, &sheet.work)?;
        Ok((sheet, view, quotes))
    })?;
    let list = &sheet.work.content.relationship_assertions;
    let edits = caller.can("case:write");
    Ok(sheet.page(html! {
        section {
            h2 { "Relaciones registradas" }
            p.muted { "Son afirmaciones de tu equipo dentro de este caso. No se publican ni se mezclan con otras empresas." }
            @if list.is_empty() { p { "No hay relaciones registradas." } }
            @for (item, state) in list.iter().zip(&view.items) { (one(&sheet, item, state, &caller)) }
        }
        @if edits { (recorder(&sheet, &quotes)) }
    }))
}

fn one(
    sheet: &Sheet,
    item: &Relationship,
    state: &RelationshipInterpretation,
    caller: &Caller,
) -> Html {
    let side =
        |label: &Option<String>| label.clone().unwrap_or_else(|| "Dato no disponible".into());
    let path = format!("relaciones/{}", item.assertion_id);
    let decided = [RelationReview::Accepted, RelationReview::Rejected, RelationReview::Disputed]
        .map(|review| Choice::new(review.as_str(), review.label()));
    let open = item.review != RelationReview::Withdrawn;
    html! {
        article {
            h3 { (side(&state.source_label)) " " (item.terms.relation.label().to_lowercase()) " " (side(&state.target_label)) }
            div.row { (words::relation(item.review)) @if state.evidence_state != EvidenceState::Current { (ui::line_with(ui::Line::Review, state.evidence_state.label())) } }
            p { (item.rationale) }
            @for quote in &state.quotes { blockquote { "«" (excerpt(quote, 400)) "»" } }
            (ui::facts([
                ("Registró", html! { (sheet.names.of(&item.updated_by)) }),
                ("A la fecha", html! { (time::date(item.terms.as_of)) }),
                ("Desde", html! { @match item.terms.valid_from { Some(day) => (time::date(day)), None => "Sin dato" } }),
                ("Hasta", html! { @match item.terms.valid_to { Some(day) => (time::date(day)), None => "Sin dato" } }),
            ]))
            @if !item.review_reason.is_empty() { p.muted { "Revisión: " (item.review_reason) } }
            @if open && caller.can("case:review") {
                (ui::more("Revisar esta relación", sheet.form(&path, html! {
                    (ui::hidden("assertion", &item.sha256))
                    (ui::radios("review", "Tu conclusión", &decided, ""))
                    (ui::textarea("rationale", "Razón").max(2000).hint("Al menos diez caracteres."))
                    (ui::submit("Guardar revisión"))
                })))
            }
            @if open && caller.can("case:write") {
                (ui::more("Retirar esta relación", sheet.form(&format!("{path}/retirar"), html! {
                    (ui::hidden("assertion", &item.sha256))
                    (ui::textarea("rationale", "Por qué la retiras").max(2000).hint("Al menos diez caracteres."))
                    (ui::submit("Retirar"))
                })))
            }
        }
    }
}

/// A value read from a document, written as text a form can carry.
fn encode(text: &DocumentText) -> String {
    traza_kit::canonical(text)
}

fn decode(value: &str, field: &str) -> Result<Citation> {
    serde_json::from_str(value)
        .map(Citation::Document)
        .map_err(|_| Error::validation(Some(field.into()), "FIELD_REQUIRED"))
}

fn recorder(sheet: &Sheet, quotes: &[(DocumentText, String)]) -> Html {
    if quotes.is_empty() {
        return ui::note(
            Tone::Info,
            "Para registrar una relación hace falta un documento",
            html! { "Sube el documento y marca los datos que la prueban. " a href=(sheet.href("documentos")) { "Ir a documentos" } },
        );
    }
    let read: Vec<_> =
        quotes.iter().map(|(text, quote)| Choice::new(encode(text), excerpt(quote, 90))).collect();
    html! {
        section {
            h2 { "Registrar una relación" }
            (sheet.form("relaciones", html! {
                (ui::radios("relation", "La empresa del caso", &options!(Relation), ""))
                (ui::select("target", "Con quién o dónde", read.clone()).hint("Elige el dato leído en un documento que lo nombra. La relación solo se acepta con datos que otra persona ya revisó."))
                (ui::multi("support", "Qué lo demuestra", &read, &[]))
                (ui::date("valid_from", "Desde").optional())
                (ui::date("valid_to", "Hasta").optional())
                (ui::textarea("rationale", "Por qué lo afirmas").max(2000).hint("Al menos diez caracteres."))
                (ui::submit("Registrar relación"))
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Record {
    revision: i64,
    relation: Relation,
    target: String,
    #[serde(default)]
    support: Vec<String>,
    valid_from: Option<NaiveDate>,
    valid_to: Option<NaiveDate>,
    rationale: Str<10, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReviewForm {
    revision: i64,
    assertion: Digest,
    review: RelationReview,
    rationale: Str<10, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Withdraw {
    revision: i64,
    assertion: Digest,
    rationale: Str<10, 2000>,
}
unchecked!(Record, ReviewForm, Withdraw);

/// Runs a command on the version the person saw, or returns what it already produced.
fn command(
    caller: &Caller,
    case: &str,
    expected: i64,
    key: &traza_db::Key,
    run: impl FnOnce(&traza_db::Tx, &Cases, &Revision) -> Result<Revision>,
) -> Result<Revision> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        if let Some(done) = cases.repeated(tx, key, case, expected)? {
            return Ok(done);
        }
        let work = cases.get(tx, case, None)?;
        crate::same_version(work.revision, expected)?;
        run(tx, cases, &work)
    })
}

async fn record(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Record>,
) -> Out<Response> {
    let citations =
        form.support.iter().map(|text| decode(text, "support")).collect::<Result<_>>()?;
    let target = decode(&form.target, "target")?;
    command(&caller, &case, form.revision, &key, |tx, cases, work| {
        let subject = work
            .evidence
            .iter()
            .find(|item| item.kind == EvidenceKind::Directory)
            .ok_or_else(crate::citation::invalid)?;
        let body = RecordRelationship {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            assertion_id: crate::short_id("relationship-", &json!([case, key.as_str()]))?,
            prior_sha256: None,
            terms: Terms {
                source: Endpoint::Directory {
                    evidence_id: subject.evidence_id.clone(),
                    evidence_sha256: subject.sha256.clone(),
                },
                target: Endpoint::Document {
                    entity_kind: form.relation.target(),
                    citation: target,
                },
                relation: form.relation,
                as_of: time::today(),
                valid_from: form.valid_from,
                valid_to: form.valid_to,
                date_basis: "reviewer_declared".into(),
            },
            citations: List::new(citations).map_err(crate::full("citas"))?,
            rationale: form.rationale,
        };
        body.check()?;
        cases.record_relationship(tx, &case, &body, &key)
    })?;
    Ok(back(&case, "relaciones", "Relación registrada"))
}

async fn review(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<ReviewForm>,
) -> Out<Response> {
    command(&caller, &case, form.revision, &key, |tx, cases, work| {
        let body = ReviewRelationship {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            assertion_sha256: form.assertion,
            review: form.review,
            rationale: form.rationale,
        };
        body.check()?;
        cases.review_relationship(tx, &case, &id, &body, &key)
    })?;
    Ok(back(&case, "relaciones", "Revisión guardada"))
}

async fn withdraw(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Withdraw>,
) -> Out<Response> {
    command(&caller, &case, form.revision, &key, |tx, cases, work| {
        let body = WithdrawRelationship {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            assertion_sha256: form.assertion,
            rationale: form.rationale,
        };
        cases.withdraw_relationship(tx, &case, &id, &body, &key)
    })?;
    Ok(back(&case, "relaciones", "Relación retirada"))
}
