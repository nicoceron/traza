//! A commercial opportunity: the purchases it came from, whether the offer fits and what's next.

use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{Check, Digest, Error, Identifier, List, Note, Str, Text, digest, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice, Section, Tone},
};

use super::{Sheet, back, desk::Desk, evidence, start, words};
use crate::{
    Cases, api,
    assessment::{AssessmentKind, AssessmentView, Conclusion, RecordAssessment},
    buyer::{Observation, OpportunityEvidence, Phase},
    citation::{Citation, SourceText},
    opportunity,
    renewal::{Preview, RenewalOutcome, RenewalRequest, SaveRenewal, Selection},
    work::{Evidence, EvidenceKind, Qualification, Stage},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/opportunity", deal)
        .form("/cases/{case}/opportunity", qualify)
        .form("/cases/{case}/evaluaciones", assess)
        .form("/cases/{case}/renovacion", preview)
        .form("/cases/{case}/renovacion/guardar", keep)
}

/// Public records of the case, with the evidence that holds them.
fn records(sheet: &Sheet) -> traza_kit::Result<Option<(&Evidence, OpportunityEvidence)>> {
    let item = sheet.work.evidence.iter().find(|item| item.kind == EvidenceKind::Procurement);
    item.map(|item| Ok((item, OpportunityEvidence::read(item)?))).transpose()
}

async fn deal(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let started = caller.read(|tx| {
        let found = cases.get(tx, &case, None);
        match found {
            Err(error) if error.is("WORK_NOT_FOUND") => Ok(false),
            found => found.map(|_| true),
        }
    })?;
    if !started {
        return waiting(&caller, &case);
    }
    let (desk, view) = caller.read(|tx| {
        let desk = Desk::open(tx, &case, cases)?;
        let view = cases.assessments(tx, &desk.work)?;
        Ok((desk, view))
    })?;
    let edits = caller.can("case:write");
    let saved = records(&desk)?;
    Ok(desk.page(html! {
        @if let Some(deal) = &desk.work.content.qualification { (progress(deal.status)) }
        div.split {
            div.stack {
                @if let Some((_, saved)) = &saved {
                    section {
                        h2 { "Compras guardadas" }
                        (evidence::purchases(saved.chosen()))
                    }
                }
                (fit(&desk, &view, saved.as_ref(), edits))
                @if let Some((item, saved)) = &saved {
                    @if saved.snapshot.scope.stage == Phase::Contracts { (renewals(&desk, item, saved, edits)) }
                }
            }
            aside.stack {
                @if let Some(deal) = &desk.work.content.qualification { (plan(&desk, deal, edits)) }
            }
        }
    }))
}

/// Saved purchases nobody has started to analyse.
fn waiting(caller: &Caller, case: &str) -> Out<Page> {
    let (saved, left) =
        caller.read(|tx| Ok((opportunity::of_case(tx, case)?, start::begun(tx, case)?)))?;
    let place = saved.chosen().find_map(|row| row.buyer_department.clone());
    Ok(Page::new(saved.intent.title.as_str(), Section::Cases)
        .crumb("/cases", "Casos")
        .lead("Empieza el análisis para decidir si vale la pena presentarse a estas compras.")
        .body(html! {
            section { h2 { "Compras guardadas" } (evidence::purchases(saved.chosen())) }
            @if !saved.intent.note.is_empty() { section { h2 { "Nota" } p { (saved.intent.note) } } }
            @if caller.can("case:write") {
                section { h2 { "Empezar el análisis" } (start::begin_form(&left, case, &saved.intent.specification, place.as_deref().unwrap_or("Colombia"))) }
            }
        }))
}

fn progress(stage: Stage) -> Html {
    let path = [Stage::Discovered, Stage::Triage, Stage::Qualified, Stage::Pursuing, Stage::Won];
    match path.iter().position(|item| *item == stage) {
        Some(index) => ui::steps(&path.map(Stage::label), index),
        None => html! { p { (words::stage(stage)) } },
    }
}

fn plan(desk: &Desk, deal: &Qualification, edits: bool) -> Html {
    let next: Vec<_> = std::iter::once(deal.status)
        .chain(deal.status.next().iter().copied())
        .map(|stage| Choice::new(stage.as_str(), stage.label()))
        .collect();
    let mut rows = vec![("Etapa", words::stage(deal.status))];
    let mut line = |name: &'static str, text: &str| {
        if !text.is_empty() {
            let text = text.to_owned();
            rows.push((name, html! { (text) }));
        }
    };
    line("Qué sigue", &deal.next_action);
    line("Por qué encaja", &deal.fit_reasons);
    line("Qué lo impide", &deal.exclusions);
    line("Qué falta saber", &deal.missing_evidence);
    line("Razón de la etapa", &deal.rationale);
    if let Some(day) = deal.due_date {
        rows.push(("Para cuándo", words::deadline(day)));
    }
    // A stage other than the first one always has a reason.
    let first = deal.status == Stage::Discovered;
    let reason = ui::textarea("rationale", "Por qué queda en esa etapa").value(&deal.rationale);
    let reason =
        if first { reason.optional().hint("Obligatorio si cambias la etapa.") } else { reason };
    html! {
        section id="plan" {
            h2 { "Plan" }
            (ui::facts_lines(rows))
        }
        @if edits {
            (ui::more("Actualizar el plan", desk.long_form("opportunity", "El plan", html! {
                @let stage = ui::select("status", "Etapa", next).value(deal.status);
                @if first { (stage.hint("Primero va en evaluación. Desde ahí se puede calificar.")) } @else { (stage) }
                (reason.max(4000))
                (ui::textarea("fit_reasons", "Por qué encaja con lo que ofreces").value(&deal.fit_reasons).max(4000).optional())
                (ui::textarea("exclusions", "Qué lo impide").value(&deal.exclusions).max(4000).optional())
                (ui::textarea("missing_evidence", "Qué falta saber").value(&deal.missing_evidence).max(4000).optional())
                (ui::text("next_action", "Qué sigue").value(&deal.next_action).max(1000).optional())
                (ui::date("due_date", "Para cuándo").maybe(deal.due_date).optional())
                @if matches!(deal.status, Stage::Pursuing | Stage::Won) {
                    (ui::textarea("win_receipt", "Qué demuestra que ganaste").value(&deal.win_receipt).max(4000).optional()
                        .hint("El número del contrato o el acto de adjudicación."))
                }
                (ui::submit("Guardar plan"))
            })))
        }
    }
}

fn fit(
    desk: &Desk,
    view: &AssessmentView,
    saved: Option<&(&Evidence, OpportunityEvidence)>,
    edits: bool,
) -> Html {
    let list = &desk.work.content.commercial_assessments;
    html! {
        section id="evaluaciones" {
            h2 { "Lo que piden y lo que ofreces" }
            p.muted { "Para pasar a calificada, una persona debe citar qué parte de la compra cumple. La opinión queda firmada con su nombre." }
            @if list.is_empty() { p { "Nadie ha evaluado esta compra." } }
            @for (item, state) in list.iter().zip(&view.items) {
                article {
                    h3 { (item.requirement) }
                    div.row { (words::assessment(state.status)) span { (item.conclusion.label()) } span.muted { (desk.names.of(&item.assessed_by)) ", " (time::moment(item.assessed_at)) } }
                    p { (item.rationale) }
                    @for quote in &state.quotes { blockquote { "«" (quote) "»" } }
                }
            }
            @if edits && desk.work.content.scope.specification.is_empty() {
                p { "Para comparar hace falta saber qué ofreces. " a href=(desk.href("#alcance")) { "Escríbelo en la especificación del alcance" } "." }
            } @else if let (true, Some((_, saved))) = (edits, saved) {
                @let rows: Vec<_> = saved.chosen().map(|row| Choice::new(&row.observation_id, format!("{}, {}", row.buyer_name, row.record_id))).collect();
                (ui::more("Evaluar con una cita", desk.long_form("evaluaciones", "La evaluación de una compra", html! {
                    (ui::select("observation", "Compra", rows))
                    (ui::text("requirement", "Qué piden").max(1000).placeholder("Papel carta de 75 gramos"))
                    (ui::textarea("quote", "Copia el fragmento que lo dice").max(2000)
                        .hint("Debe estar igual en la descripción publicada."))
                    (ui::radios("conclusion", "Lo que ofreces cumple", &options!(Conclusion), ""))
                    (ui::textarea("rationale", "Por qué").max(2000).hint("Al menos diez caracteres."))
                    (ui::submit("Guardar evaluación"))
                })))
            }
        }
    }
}

fn renewals(sheet: &Sheet, item: &Evidence, saved: &OpportunityEvidence, edits: bool) -> Html {
    let reviews = &sheet.work.content.renewal_reviews;
    html! {
        section id="renovacion" {
            h2 { "Contratos que terminan" }
            p.muted { "Traza compara la fecha publicada con el plazo que elijas. No anuncia una renovación ni una licitación nueva." }
            @for review in reviews {
                article {
                    @let result = &review.preview.evaluation;
                    h3 { (review.preview.proof.row.buyer_name) }
                    p { (result.outcome.label()) ". " (result.reason.label())
                        @if let Some(day) = result.end_calendar_date { ", el " (time::date(day)) } "." }
                    p { (review.rationale) }
                }
            }
            @if edits {
                @let rows: Vec<_> = saved.chosen().map(|row| Choice::new(&row.observation_id, contract(row))).collect();
                (ui::more("Revisar si un contrato está por terminar", sheet.form("renovacion", html! {
                    (ui::hidden("evidence", &item.evidence_id))
                    (ui::select("observation", "Contrato", rows))
                    (ui::date("planning_date", "Mirar desde").value(time::today()))
                    (ui::number("horizon_days", "Durante cuántos días").value(180).between(Some(1), Some(3660)))
                    (ui::submit("Consultar el contrato"))
                })))
            }
        }
    }
}

fn contract(row: &Observation) -> String {
    let end = row.end_date.as_deref().map(|day| format!(", termina {}", evidence::short(day)));
    format!("{}, {}{}", row.buyer_name, row.record_id, end.unwrap_or_default())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Plan {
    revision: i64,
    status: Stage,
    #[serde(default)]
    rationale: Note,
    #[serde(default)]
    fit_reasons: Note,
    #[serde(default)]
    exclusions: Note,
    #[serde(default)]
    missing_evidence: Note,
    #[serde(default)]
    next_action: Str<0, 1000>,
    due_date: Option<NaiveDate>,
    #[serde(default)]
    win_receipt: Note,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Assess {
    revision: i64,
    observation: Identifier,
    requirement: Text,
    quote: String,
    conclusion: Conclusion,
    rationale: Str<10, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Look {
    revision: i64,
    evidence: Identifier,
    observation: String,
    planning_date: NaiveDate,
    horizon_days: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Keep {
    revision: i64,
    evidence: Identifier,
    observation: String,
    planning_date: NaiveDate,
    horizon_days: i64,
    proof: String,
    preview: Digest,
    rationale: Str<1, 4000>,
}
unchecked!(Plan, Assess, Look, Keep);

async fn qualify(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Plan>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            // The proof of an award is only asked for in the last stages. The others leave it.
            let before = content.qualification.take().unwrap_or_default();
            let asked = matches!(before.status, Stage::Pursuing | Stage::Won);
            let win_receipt = if asked { form.win_receipt } else { before.win_receipt };
            content.qualification = Some(Qualification {
                status: form.status,
                fit_reasons: form.fit_reasons,
                exclusions: form.exclusions,
                missing_evidence: form.missing_evidence,
                rationale: form.rationale,
                next_action: form.next_action,
                due_date: form.due_date,
                win_receipt,
            });
            Ok(())
        })
    })?;
    Ok(back(&case, "opportunity#plan", "Plan guardado"))
}

/// Finds the quoted words in the published description, counting characters.
fn locate(description: &str, quote: &str) -> Option<(usize, usize)> {
    let quote = quote.trim();
    let start = description.find(quote).filter(|_| !quote.is_empty())?;
    let start = description[..start].chars().count();
    Some((start, start + quote.chars().count()))
}

async fn assess(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Assess>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let sheet = Sheet::load(&caller, &case)?;
    let (item, saved) = records(&sheet)?.ok_or_else(crate::citation::invalid)?;
    let row = saved.snapshot.row(&form.observation).ok_or_else(crate::citation::invalid)?;
    let citations = if form.conclusion == Conclusion::Unknown && form.quote.trim().is_empty() {
        Vec::new()
    } else {
        let (start, end) = locate(&row.description, &form.quote).ok_or_else(|| {
            Error::invalid(
                "COMMERCIAL_QUOTE_NOT_FOUND",
                "Ese fragmento no está en la descripción publicada. Cópialo tal como aparece.",
            )
            .on("quote")
        })?;
        vec![Citation::Source(SourceText {
            evidence_id: item.evidence_id.clone(),
            evidence_sha256: item.sha256.clone(),
            observation_id: form.observation.clone(),
            field: "description".into(),
            start,
            end,
            quote_sha256: Digest::new(digest(&form.quote.trim())).map_err(Error::internal)?,
        })]
    };
    let body = RecordAssessment {
        expected_revision: form.revision,
        assessment_id: crate::short_id("assessment-", &json!([case, key.as_str()]))?,
        kind: AssessmentKind::Fit,
        candidate_evidence_id: None,
        requirement: form.requirement,
        conclusion: form.conclusion,
        rationale: form.rationale,
        citations: List::new(citations).map_err(Error::internal)?,
        certificate: None,
    };
    body.check()?;
    caller.write(|tx| cases.assess_commercial(tx, &case, &body, &key))?;
    Ok(back(&case, "opportunity#evaluaciones", "Evaluación guardada"))
}

fn selection(
    sheet: &Sheet,
    evidence: &Identifier,
    observation: &str,
) -> traza_kit::Result<Selection> {
    let item = sheet.work.evidence(evidence).ok_or_else(crate::citation::invalid)?;
    Ok(Selection {
        expected_revision: sheet.work.revision,
        work_sha256: sheet.work.sha256.clone(),
        evidence_id: item.evidence_id.clone(),
        evidence_sha256: item.sha256.clone(),
        observation_id: observation.to_owned(),
    })
}

/// Reads the contract again and shows the result before anything is saved.
async fn preview(caller: Caller, Path(case): Path<String>, Form(_, form): Form<Look>) -> Out<Page> {
    let sheet = Sheet::load(&caller, &case)?;
    crate::same_version(sheet.work.revision, form.revision)?;
    let request = RenewalRequest {
        selection: selection(&sheet, &form.evidence, &form.observation)?,
        planning_date: form.planning_date,
        horizon_days: form.horizon_days,
    };
    request.check()?;
    let preview = api::renewal(&caller, &case, &request).await?;
    Ok(sheet.page(result(&sheet, &form, &preview)))
}

fn result(sheet: &Sheet, form: &Look, preview: &Preview) -> Html {
    let found = &preview.evaluation;
    let tone = match found.outcome {
        RenewalOutcome::Potential => Tone::Good,
        RenewalOutcome::Outside => Tone::Info,
        RenewalOutcome::Insufficient => Tone::Warn,
    };
    html! {
        section.narrow.stack {
            h2 { "Lo que dice hoy la fuente" }
            (ui::note(tone, found.outcome.label(), html! { (found.reason.label()) "." }))
            (ui::facts_lines([
                ("Entidad", html! { (preview.proof.row.buyer_name) }),
                ("Contrato", html! { (preview.proof.row.record_id) }),
                ("Firmado", html! { @match found.signature_calendar_date { Some(day) => (time::date(day)), None => "Sin dato" } }),
                ("Termina", html! { @match found.end_calendar_date { Some(day) => (time::date(day)), None => "Sin dato" } }),
                ("Estado publicado", html! { (preview.proof.row.source_status.as_deref().unwrap_or("Sin dato")) }),
            ]))
            ul { @for limit in &preview.limitations { li { (limit) } } }
            (sheet.form("renovacion/guardar", html! {
                (ui::hidden("evidence", &form.evidence))
                (ui::hidden("observation", &form.observation))
                (ui::hidden("planning_date", form.planning_date))
                (ui::hidden("horizon_days", form.horizon_days))
                (ui::hidden("proof", &preview.proof.proof_id))
                (ui::hidden("preview", &preview.sha256))
                (ui::textarea("rationale", "Qué harás con esto").max(4000))
                div.row {
                    button.btn.main type="submit" { "Guardar en el caso" }
                    (ui::link_btn(&sheet.href("opportunity"), "Volver sin guardar"))
                }
            }))
        }
    }
}

async fn keep(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Keep>,
) -> Out<Response> {
    let sheet = Sheet::load(&caller, &case)?;
    let repeated =
        caller.read(|tx| caller.get::<Cases>().repeated(tx, &key, &case, form.revision))?.is_some();
    if !repeated {
        crate::same_version(sheet.work.revision, form.revision)?;
        let body = SaveRenewal {
            selection: selection(&sheet, &form.evidence, &form.observation)?,
            planning_date: form.planning_date,
            horizon_days: form.horizon_days,
            proof_id: form.proof,
            preview_sha256: form.preview,
            rationale: form.rationale,
        };
        body.check()?;
        api::keep_renewal(&caller, &case, &body, &key)?;
    }
    Ok(back(&case, "opportunity#renovacion", "Revisión guardada"))
}
