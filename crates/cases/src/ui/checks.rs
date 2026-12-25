//! What has to be verified about a counterparty, and who reviewed it.

use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{
    Digest, Error, Identifier, List, Note, Result, Str, Text, text::excerpt, time, unchecked,
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice},
};

use super::{Sheet, back, desk::Desk, escalation, words};
use crate::{
    Cases,
    policy::{self, ApplyPolicy, Collection, Policy, Requirement},
    work::{
        Content, EvidenceKind, Execution, Identity, Kind, Outcome, Processing, Provenance, Review,
        ReviewCheck, Task,
    },
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/verificaciones", checks)
        .form("/cases/{case}/verificaciones", add)
        .form("/cases/{case}/verificaciones/{check}", review)
        .form("/cases/{case}/politica", apply)
        .form("/cases/{case}/reglas", write_rules)
}

async fn checks(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (desk, published, added) = caller.read(|tx| {
        let desk = Desk::open(tx, &case, cases)?;
        let added = cases.checks(tx, &desk)?;
        Ok((desk, cases.policies(tx, true, "", 50)?.items, added))
    })?;
    let edits = caller.can("case:write");
    let pinned = policy::pinned(&desk.work.evidence)?;
    let list = &desk.work.content.checks;
    let counterparty = desk.work.kind == Kind::Relationship;
    Ok(desk.page(html! {
        div.split {
            div.stack {
                section {
                    div.row.between {
                        h2 { "Verificaciones" }
                        @if edits && counterparty {
                            (desk.form("listas", html! {
                                button.btn type="submit" { "Consultar listas oficiales" }
                            }))
                        }
                    }
                    @if counterparty {
                        p.muted {
                            "Una coincidencia es un nombre parecido, no una conclusión. "
                            "No encontrar nada solo dice que esa lista no lo trae hoy."
                        }
                    }
                    @for part in &added { (part) }
                    @if list.is_empty() {
                        (ui::empty("Nada por verificar todavía", if counterparty {
                            "Aplica una política o consulta las listas oficiales para empezar."
                        } else {
                            "Agrega lo que alguien debe comprobar antes de aprobar este caso."
                        }, html! {}))
                    } @else {
                        div { @for check in list { (one(&desk, pinned.as_ref(), check, &caller)) } }
                    }
                }
            }
            aside.stack {
                @if counterparty { (applied(&desk, pinned.as_ref(), &published, &caller)) }
                @else { (rules(&desk, edits)) }
                @if edits { (extra(&desk, list.is_empty())) }
            }
        }
    }))
}

fn applied(sheet: &Sheet, pinned: Option<&Policy>, published: &[Policy], caller: &Caller) -> Html {
    let edits = caller.can("case:write");
    let choices: Vec<_> = published
        .iter()
        .map(|policy| {
            Choice::new(
                policy.binding(),
                format!("{}, versión {}", policy.content.name, policy.revision),
            )
        })
        .collect();
    html! {
        section {
            h2 { "Política" }
            @match pinned {
                Some(policy) => {
                    p { a href={ "/policies/" (policy.policy_id) } { (policy.content.name) } ", versión " (policy.revision) }
                    p.muted { (policy.content.purpose) }
                }
                None => p { "Este caso no tiene una política. Sin ella no se puede aprobar." }
            }
            @if choices.is_empty() && caller.can("policy:manage") {
                (ui::btn("/policies/nueva", "Crear una política"))
            } @else if choices.is_empty() {
                p { "Nadie ha publicado una política. Pídesela a quien administra el espacio." }
            } @else if edits {
                (ui::more(if pinned.is_some() { "Aplicar otra versión" } else { "Aplicar una política" }, sheet.form("politica", html! {
                    (ui::select("policy", "Política publicada", choices))
                    p.muted { "Aplicarla reinicia las verificaciones y la decisión del caso." }
                    (ui::submit("Aplicar"))
                })))
            }
        }
    }
}

/// The rules of a case that published policies do not cover. Without them it is not approved.
fn rules(desk: &Desk, edits: bool) -> Html {
    let scope = &desk.work.content.scope;
    let written =
        [&*scope.policy_name, &*scope.policy_version, &*scope.relationship, &*scope.activity];
    let begun = written.iter().any(|text| !text.is_empty());
    html! {
        section id="reglas" {
            h2 { "Con qué reglas se decide" }
            @if begun {
                (ui::facts_lines([
                    ("Política", html! { (scope.policy_name) @if !scope.policy_version.is_empty() { ", versión " (scope.policy_version) } }),
                    ("Relación", html! { (scope.relationship) }),
                    ("Actividad", html! { (scope.activity) }),
                ]))
            } @else {
                p { "Nadie las ha escrito. Sin ellas este caso no se puede aprobar." }
            }
            @if edits {
                (ui::more(if begun { "Cambiar las reglas" } else { "Escribir las reglas" }, desk.long_form("reglas", "Las reglas de la decisión", html! {
                    p.muted {
                        "Guardarlas deja pendientes las revisiones y la decisión."
                        @if desk.work.kind == Kind::Opportunity { " Si la compra ya está calificada, hay que evaluarla otra vez." }
                    }
                    (ui::text("policy_name", "Política que se aplica").value(&scope.policy_name).max(200).placeholder("Manual de compras"))
                    (ui::text("policy_version", "Versión").value(&scope.policy_version).max(256).placeholder("Marzo de 2026"))
                    (ui::text("relationship", "Qué relación tendrán").value(&scope.relationship).max(300).placeholder("Proveedor"))
                    (ui::text("activity", "Para qué actividad").value(&scope.activity).max(300).placeholder("Suministro de papelería"))
                    (ui::submit("Guardar reglas"))
                })))
            }
        }
    }
}

fn extra(sheet: &Sheet, first: bool) -> Html {
    ui::more(
        if first { "Agregar una verificación" } else { "Agregar otra verificación" },
        sheet.form(
            "verificaciones",
            html! {
                (ui::text("label", "Qué hay que verificar").max(1000).placeholder("Certificado de existencia y representación"))
                (ui::check("required", "Es obligatoria para aprobar", true, None))
                (ui::submit("Agregar"))
            },
        ),
    )
}

fn one(desk: &Desk, pinned: Option<&Policy>, check: &ReviewCheck, caller: &Caller) -> Html {
    let rule = pinned.and_then(|policy| policy.rule(&check.check_id));
    let asked = desk.work.content.asked(&check.check_id);
    let answered = desk.work.content.answered(&check.check_id);
    let edits = caller.can("case:write");
    html! {
        details.more id=(check.check_id) open[check.open_finding()] {
            summary {
                span.stack.tight {
                    span { (check.label) @if check.required { " " span.muted { "(obligatoria)" } } }
                    span.row { (words::support(check)) (words::review(check.review)) }
                }
            }
            div.stack {
                (ui::facts([
                    ("Consulta", html! { (check.execution.label()) }),
                    ("Identidad", words::identity(check.identity)),
                    ("De dónde sale", html! { (check.provenance.label()) }),
                    ("Vigente hasta", html! { @match check.valid_until { Some(day) => (time::date(day)), None => "Sin fecha" } }),
                ]))
                @if let Some(rule) = rule {
                    p.muted { (rule.rationale) " La evidencia vale " (hours(rule.freshness_hours)) "." }
                    @if rule.collection == Collection::Manual && rule.requirement != Requirement::NotApplicable {
                        p { "La política pide además un archivo que lo demuestre. Una persona lo propone y otra lo acepta en " a href={ (desk.href("documentos")) "#soportes" } { "Documentos" } "." }
                    }
                }
                @if !check.evidence_ids.is_empty() {
                    ul { @for id in &check.evidence_ids {
                        @if let Some(item) = desk.work.evidence(id) {
                            li { a href={ (desk.href("evidencia")) "#" (id) } { (item.title()) } ", leída el " (time::moment(item.observed_at)) }
                        }
                    } }
                }
                @if !check.receipt.is_empty() {
                    (ui::facts_lines([("Razón", html! { (check.rationale) }), ("Qué lo demuestra", html! { (check.receipt) })]))
                }
                @if let Some(task) = asked {
                    (escalation::requested(desk, task, check, caller))
                } @else if edits {
                    (ui::more(if answered.is_some() { "Cambiar lo que se revisó" } else { "Revisar" }, editor(desk, check, rule.map(|rule| rule.collection), answered)))
                    @if rule.is_some_and(|rule| rule.requirement != Requirement::NotApplicable) { (escalation::ask(desk, check, caller)) }
                }
            }
        }
    }
}

fn hours(value: i64) -> String {
    match value {
        value if value % 24 == 0 => traza_kit::fmt::count(value / 24, "día", "días"),
        value => traza_kit::fmt::count(value, "hora", "horas"),
    }
}

/// Whether what was found is about the company of the case.
pub(super) fn same_company(check: &ReviewCheck) -> Html {
    let field = ui::select("identity", "Es la misma empresa", options!(Identity))
        .value(check.identity)
        .hint("Confírmala con el NIT u otro dato, no solo con el nombre.");
    html! { (field) }
}

pub(super) fn valid_until(check: &ReviewCheck) -> Html {
    let field = ui::date("valid_until", "Vigente hasta")
        .maybe(check.valid_until)
        .optional()
        .hint("Para aprobar, debe cubrir la fecha del análisis.");
    html! { (field) }
}

/// The review form. What a source answered is not editable; what a person found out is. When
/// someone was asked for the conclusion, only they can change it.
fn editor(
    desk: &Desk,
    check: &ReviewCheck,
    collection: Option<Collection>,
    answered: Option<&Task>,
) -> Html {
    let automatic = check.processing == Processing::Calculated;
    let evidence: Vec<_> = desk
        .work
        .evidence
        .iter()
        .filter(|item| item.kind != EvidenceKind::Policy)
        .map(|item| Choice::new(&*item.evidence_id, item.title()).hint(item.kind.label()))
        .collect();
    let chosen: Vec<&str> = check.evidence_ids.iter().map(|id| &**id).collect();
    // Only a list that answered can say that there is no match.
    let listed = desk
        .work
        .evidence
        .iter()
        .any(|item| matches!(item.kind, EvidenceKind::Screening | EvidenceKind::PrivateList));
    let findings: Vec<_> = Outcome::ALL
        .iter()
        .filter(|found| **found != Outcome::NoMatch || listed || check.outcome == Outcome::NoMatch)
        .map(|found| Choice::new(found.as_str(), words::by_hand(*found)))
        .collect();
    let reviews: Vec<_> = options!(Review)
        .into_iter()
        .filter(|choice| choice.value != Review::Escalated.as_str())
        .collect();
    desk.long_form(
        &format!("verificaciones/{}", check.check_id),
        &format!("La revisión de {}", excerpt(&check.label, 200)),
        html! {
            @if let Some(task) = answered {
                p.muted { (desk.names.of(&task.owner)) " ya respondió esta revisión. Si cambias algo aquí, tiene que responder otra vez." }
            }
            @if !automatic {
                @if collection == Some(Collection::Manual) {
                    p { "Esta verificación la hace una persona. Registra qué consultaste y qué encontraste." }
                }
                (ui::select("execution", "La consulta", options!(Execution)).value(check.execution))
                (ui::select("outcome", "Qué encontraste", findings).value(check.outcome))
                (ui::select("provenance", "De dónde sale", options!(Provenance)).value(check.provenance))
                @if !evidence.is_empty() { (ui::multi("evidence", "Evidencia del caso", &evidence, &chosen)) }
            }
            (same_company(check))
            @if answered.is_none() {
                (ui::radios("review", "Tu conclusión", &reviews, if check.review == Review::Escalated { "unreviewed" } else { check.review.as_str() }))
                (ui::textarea("rationale", "Razón").value(&check.rationale).max(4000).optional())
                (ui::textarea("receipt", "Qué lo demuestra").value(&check.receipt).max(4000).optional()
                    .hint("Obligatorio para aceptar o descartar."))
            }
            (valid_until(check))
            (ui::submit(if answered.is_some() { "Guardar y pedir otra respuesta" } else { "Guardar revisión" }))
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AddCheck {
    revision: i64,
    label: Text,
    #[serde(default)]
    required: bool,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ReviewForm {
    revision: i64,
    execution: Option<Execution>,
    outcome: Option<Outcome>,
    provenance: Option<Provenance>,
    #[serde(default)]
    evidence: Vec<Identifier>,
    identity: Identity,
    /// Absent when someone else was asked for the conclusion.
    review: Option<Review>,
    #[serde(default)]
    rationale: Note,
    #[serde(default)]
    receipt: Note,
    valid_until: Option<NaiveDate>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ApplyForm {
    revision: i64,
    policy: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Rules {
    revision: i64,
    policy_name: Str<1, 200>,
    policy_version: Str<1, 256>,
    relationship: Str<1, 300>,
    activity: Str<1, 300>,
}
unchecked!(AddCheck, ReviewForm, ApplyForm, Rules);

pub(super) fn gone() -> Error {
    Error::missing("CHECK_NOT_FOUND", "Esa verificación ya no está en el caso.")
}

pub(super) fn find<'a>(content: &'a mut Content, id: &str) -> Result<&'a mut ReviewCheck> {
    let mut checks = content.checks.as_mut_slice().iter_mut();
    checks.find(|check| *check.check_id == *id).ok_or_else(gone)
}

async fn add(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<AddCheck>,
) -> Out<Response> {
    let id = crate::short_id("check-", &json!([case, key.as_str()]))?;
    let place = words::check_place(&id);
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let check = ReviewCheck::new(id, form.label, form.required);
            content.checks.try_push(check).map_err(crate::full("verificaciones"))
        })
    })?;
    Ok(back(&case, &place, "Verificación agregada"))
}

async fn write_rules(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Rules>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let scope = &mut content.scope;
            scope.policy_name = Str::clip(&*form.policy_name);
            scope.policy_version = Str::clip(&*form.policy_version);
            scope.relationship = Str::clip(&*form.relationship);
            scope.activity = Str::clip(&*form.activity);
            Ok(())
        })
    })?;
    Ok(back(&case, "verificaciones#reglas", "Reglas guardadas"))
}

async fn review(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<ReviewForm>,
) -> Out<Response> {
    let saved = caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |prior, content| {
            let check = find(content, &id)?;
            if check.processing != Processing::Calculated {
                check.execution = form.execution.unwrap_or(check.execution);
                check.outcome = form.outcome.unwrap_or(check.outcome);
                check.provenance = form.provenance.unwrap_or(check.provenance);
                check.evidence_ids = List::new(form.evidence).map_err(crate::full("evidencias"))?;
                // Whoever writes down what they found has already looked.
                if check.outcome.answers() && check.execution == Execution::NotRequested {
                    check.execution = Execution::Succeeded;
                }
            }
            check.identity = form.identity;
            check.valid_until = form.valid_until;
            match form.review {
                Some(review) => {
                    check.review = review;
                    check.rationale = form.rationale;
                    check.receipt = form.receipt;
                    Ok(())
                }
                None if prior.content.answered(&id).is_some() => Ok(()),
                None => Err(Error::validation(Some("review".into()), "FIELD_REQUIRED")),
            }
        })
    })?;
    let message = if saved.content.asked(&id).is_some() {
        "Guardado. Quien la revisó tiene que responder otra vez"
    } else {
        "Revisión guardada"
    };
    Ok(back(&case, &words::check_place(&id), message))
}

async fn apply(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<ApplyForm>,
) -> Out<Response> {
    let parts = (|| {
        let (id, rest) = form.policy.split_once('@')?;
        let (revision, sha) = rest.split_once(':')?;
        Some((Identifier::new(id).ok()?, revision.parse().ok()?, Digest::new(sha).ok()?))
    })();
    let (policy_id, policy_revision, policy_sha256) =
        parts.ok_or_else(|| Error::validation(Some("policy".into()), "FIELD_REQUIRED"))?;
    let body =
        ApplyPolicy { expected_revision: form.revision, policy_id, policy_revision, policy_sha256 };
    caller.write(|tx| caller.get::<Cases>().apply_policy(tx, &case, &body, &key))?;
    Ok(back(&case, "verificaciones", "Política aplicada"))
}
