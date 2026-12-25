//! Links between the company of a case and others, each one supported by a document.

use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{Check, Digest, Error, List, Result, Str, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice, Tone},
};

use super::{Sheet, back, desk::Desk, words};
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
    let (desk, view, quotes) = caller.read(|tx| {
        let desk = Desk::open(tx, &case, cases)?;
        let view = cases.relationships(tx, &desk.work)?;
        let quotes = cases.quotes(tx, &desk.work)?;
        Ok((desk, view, quotes))
    })?;
    let list = &desk.work.content.relationship_assertions;
    let edits = caller.can("case:write");
    Ok(desk.page(html! {
        section {
            h2 { "Relaciones registradas" }
            p.muted { "Son afirmaciones de tu equipo dentro de este caso. No se publican ni se mezclan con otras empresas." }
            @if list.is_empty() { p { "No hay relaciones registradas." } }
            @for (item, state) in list.iter().zip(&view.items) { (one(&desk, item, state, &quotes, &caller)) }
        }
        @if edits { (recorder(&desk, &quotes)) }
    }))
}

/// The name of one side. A relationship that no longer stands keeps the name it had, as long as
/// the case still holds it.
fn side(
    sheet: &Sheet,
    quotes: &[(DocumentText, String)],
    label: Option<&String>,
    endpoint: &Endpoint,
) -> String {
    let kept = || match endpoint {
        Endpoint::Directory { evidence_id, .. } => {
            sheet.work.evidence(evidence_id)?.text("name").map(str::to_owned)
        }
        Endpoint::Document { citation, .. } => {
            let found = quotes.iter().find(|(text, _)| citation.document() == Some(text));
            found.map(|(_, value)| value.clone())
        }
    };
    label.cloned().or_else(kept).unwrap_or_else(|| "un dato que ya no está disponible".into())
}

fn one(
    desk: &Desk,
    item: &Relationship,
    state: &RelationshipInterpretation,
    quotes: &[(DocumentText, String)],
    caller: &Caller,
) -> Html {
    let source = side(desk, quotes, state.source_label.as_ref(), &item.terms.source);
    let target = side(desk, quotes, state.target_label.as_ref(), &item.terms.target);
    let writers: Vec<_> = item.material_authors.iter().map(|id| desk.names.of(id)).collect();
    let path = format!("relaciones/{}", item.assertion_id);
    let author = item.material_authors.iter().any(|id| **id == *caller.viewer.principal);
    let decided: Vec<_> =
        [RelationReview::Accepted, RelationReview::Rejected, RelationReview::Disputed]
            .into_iter()
            .filter(|review| !author || *review != RelationReview::Accepted)
            .map(|review| Choice::new(review.as_str(), review.label()))
            .collect();
    let open = item.review != RelationReview::Withdrawn;
    html! {
        article.stack.tight id=(item.assertion_id) {
            h3 { (source) " " (item.terms.relation.label().to_lowercase()) " " (target) }
            div.row {
                (words::relation(item.review))
                @if open && state.evidence_state != EvidenceState::Current { (ui::line_with(ui::Line::Review, state.evidence_state.label())) }
            }
            p { (item.rationale) }
            @for quote in &state.quotes { blockquote { "«" (excerpt(quote, 400)) "»" } }
            (ui::facts([
                ("La registró", html! { (writers.join(", ")) }),
                ("A la fecha", html! { (time::date(item.terms.as_of)) }),
                ("Desde", html! { @match item.terms.valid_from { Some(day) => (time::date(day)), None => "Sin dato" } }),
                ("Hasta", html! { @match item.terms.valid_to { Some(day) => (time::date(day)), None => "Sin dato" } }),
            ]))
            @if let (Some(who), Some(when)) = (&item.reviewed_by, item.reviewed_at) {
                p.muted { (desk.names.of(who)) @if open { " la revisó" } @else { " la retiró" } " el " (time::moment(when)) ". " (item.review_reason) }
            }
            @if open && caller.can("case:review") {
                (ui::more(if item.reviewed_by.is_some() { "Cambiar la revisión" } else { "Revisar esta relación" }, desk.long_form(&path, &format!("La revisión de la relación con {target}"), html! {
                    (ui::hidden("assertion", &item.sha256))
                    @if author { p.muted { "La escribiste tú, así que aceptarla le toca a otra persona." } }
                    (ui::radios("review", "Tu conclusión", &decided, ""))
                    (ui::textarea("rationale", "Razón").max(2000).hint("Al menos diez caracteres."))
                    (ui::submit("Guardar revisión"))
                })))
            }
            @if open && caller.can("case:write") {
                (ui::more("Retirar esta relación", desk.long_form(&format!("{path}/retirar"), &format!("El retiro de la relación con {target}"), html! {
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

fn recorder(desk: &Desk, quotes: &[(DocumentText, String)]) -> Html {
    if quotes.is_empty() {
        return ui::note(
            Tone::Info,
            "Para registrar una relación hace falta un documento",
            html! { "Sube el documento y marca los datos que la prueban. " a href=(desk.href("documentos")) { "Ir a documentos" } },
        );
    }
    let read: Vec<_> =
        quotes.iter().map(|(text, quote)| Choice::new(encode(text), excerpt(quote, 90))).collect();
    html! {
        section {
            h2 { "Registrar una relación" }
            (desk.long_form("relaciones", "Una relación nueva", html! {
                (ui::radios("relation", "La empresa del caso", &options!(Relation), ""))
                (ui::select("target", "Con quién o dónde", read.clone()).hint("Elige el dato leído en un documento que lo nombra."))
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
    let id = crate::short_id("relationship-", &json!([case, key.as_str()]))?;
    let place = format!("relaciones#{id}");
    command(&caller, &case, form.revision, &key, |tx, cases, work| {
        let subject = work
            .evidence
            .iter()
            .find(|item| item.kind == EvidenceKind::Directory)
            .ok_or_else(crate::citation::invalid)?;
        let body = RecordRelationship {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            assertion_id: id,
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
    Ok(back(&case, &place, "Relación registrada"))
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
    Ok(back(&case, &format!("relaciones#{id}"), "Revisión guardada"))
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
    Ok(back(&case, &format!("relaciones#{id}"), "Relación retirada"))
}
