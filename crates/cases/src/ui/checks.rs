//! What has to be verified about a counterparty, and who reviewed it.

use chrono::NaiveDate;
use serde::Deserialize;
use serde_json::json;
use traza_kit::{
    Check, Digest, Error, Identifier, List, Note, Str, Text, text::excerpt, time, unchecked,
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice, Tone},
};

use super::{Sheet, back, desk::Desk, people, words};
use crate::{
    Cases, digest_of,
    escalation::{ChangeEscalation, Escalation, EscalationAction, RequestEscalation},
    policy::{self, ApplyPolicy, Collection, Policy, Requirement},
    work::{
        EvidenceKind, Execution, Identity, Outcome, Processing, Provenance, Review, ReviewCheck,
        Task, TaskStatus,
    },
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/verificaciones", checks)
        .form("/cases/{case}/verificaciones", add)
        .form("/cases/{case}/verificaciones/{check}", review)
        .form("/cases/{case}/politica", apply)
        .form("/cases/{case}/escaladas", escalate)
        .form("/cases/{case}/escaladas/{task}", change)
}

async fn checks(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (desk, published) = caller
        .read(|tx| Ok((Desk::open(tx, &case, cases)?, cases.policies(tx, true, "", 50)?.items)))?;
    let edits = caller.can("case:write");
    let pinned = policy::pinned(&desk.work.evidence)?;
    let list = &desk.work.content.checks;
    Ok(desk.page(html! {
        div.split {
            div.stack {
                section {
                    div.row.between {
                        h2 { "Verificaciones" }
                        @if edits {
                            (desk.form("listas", html! {
                                button.btn type="submit" { "Consultar listas oficiales" }
                            }))
                        }
                    }
                    p.muted {
                        "Una coincidencia es un nombre parecido, no una conclusión. "
                        "No encontrar nada solo dice que esa lista no lo trae hoy."
                    }
                    @if list.is_empty() {
                        (ui::empty("Nada por verificar todavía", "Aplica una política o consulta las listas oficiales para empezar.", html! {}))
                    } @else {
                        div { @for check in list { (one(&desk, pinned.as_ref(), check, &caller)) } }
                    }
                }
            }
            aside.stack {
                (applied(&desk, pinned.as_ref(), &published, &caller))
                @if edits { (extra(&desk)) }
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

fn extra(sheet: &Sheet) -> Html {
    ui::more(
        "Agregar otra verificación",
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
    let asked = desk.work.content.tasks.iter().find(|task| {
        task.status == TaskStatus::Open
            && task.escalation.as_ref().is_some_and(|e| e.basis.check_id == check.check_id)
    });
    let edits = caller.can("case:write");
    html! {
        details.more open[check.open_finding()] {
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
                    (escalated(desk, task, caller))
                } @else if edits {
                    (ui::more("Revisar", editor(desk, check, rule.map(|rule| rule.collection))))
                    @if rule.is_some_and(|rule| rule.requirement != Requirement::NotApplicable) { (ask(desk, check, caller)) }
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

/// The review form. What a source answered is not editable; what a person found out is.
fn editor(desk: &Desk, check: &ReviewCheck, collection: Option<Collection>) -> Html {
    let automatic = check.processing == Processing::Calculated;
    let evidence: Vec<_> = desk
        .work
        .evidence
        .iter()
        .filter(|item| item.kind != EvidenceKind::Policy)
        .map(|item| Choice::new(&*item.evidence_id, item.title()).hint(item.kind.label()))
        .collect();
    let chosen: Vec<&str> = check.evidence_ids.iter().map(|id| &**id).collect();
    let reviews: Vec<_> = options!(Review)
        .into_iter()
        .filter(|choice| choice.value != Review::Escalated.as_str())
        .collect();
    desk.long_form(
        &format!("verificaciones/{}", check.check_id),
        &format!("La revisión de {}", excerpt(&check.label, 200)),
        html! {
            @if !automatic {
                @if collection == Some(Collection::Manual) {
                    p { "Esta verificación la hace una persona. Registra qué consultaste y qué encontraste." }
                }
                (ui::select("execution", "La consulta", options!(Execution)).value(check.execution))
                (ui::select("outcome", "Qué encontraste", options!(Outcome)).value(check.outcome))
                (ui::select("provenance", "De dónde sale", options!(Provenance)).value(check.provenance))
                @if !evidence.is_empty() { (ui::multi("evidence", "Evidencia del caso", &evidence, &chosen)) }
            }
            (ui::select("identity", "Es la misma empresa", options!(Identity)).value(check.identity)
                .hint("Confírmala con el NIT u otro dato, no solo con el nombre."))
            (ui::radios("review", "Tu conclusión", &reviews, if check.review == Review::Escalated { "unreviewed" } else { check.review.as_str() }))
            (ui::textarea("rationale", "Razón").value(&check.rationale).max(4000).optional())
            (ui::textarea("receipt", "Qué lo demuestra").value(&check.receipt).max(4000).optional()
                .hint("Obligatorio para aceptar o descartar."))
            (ui::date("valid_until", "Vigente hasta").maybe(check.valid_until).optional()
                .hint("Para aprobar, debe cubrir la fecha del análisis."))
            (ui::submit("Guardar revisión"))
        },
    )
}

fn reviewers(sheet: &Sheet, caller: &Caller) -> Vec<Choice> {
    people(&sheet.people, |person| {
        person.principal_id != caller.viewer.principal
            && ["case:read", "case:write", "case:review"].iter().all(|need| person.can(need))
    })
}

fn ask(desk: &Desk, check: &ReviewCheck, caller: &Caller) -> Html {
    let reviewers = reviewers(desk, caller);
    let body = if reviewers.is_empty() {
        html! { p { "Nadie más en el espacio puede revisar casos. " a href="/team" { "Agrega a alguien" } "." } }
    } else {
        desk.long_form(
            &format!("escaladas#{}", check.check_id),
            &format!("La revisión que ibas a pedir de {}", excerpt(&check.label, 200)),
            html! {
                (ui::hidden("check", &check.check_id))
                (ui::select("assignee", "Quién la revisa", reviewers))
                (ui::date("due_date", "Para cuándo").between(Some(time::today()), None::<NaiveDate>))
                (ui::textarea("reason", "Qué debe mirar").max(4000))
                (ui::submit("Pedir la revisión"))
            },
        )
    };
    ui::more("Pedir a otra persona que la revise", body)
}

fn escalated(desk: &Desk, task: &Task, caller: &Caller) -> Html {
    let Some(escalation) = &task.escalation else { return html! {} };
    let mine = *task.owner == *caller.viewer.principal;
    let path = format!("escaladas/{}", task.task_id);
    let act = |title: &str, action: EscalationAction, button: &str, fields: Html| {
        ui::more(
            title,
            desk.long_form(
                &format!("{path}#{action}"),
                &format!("{title}, {}", excerpt(&task.title, 200)),
                html! {
                    (ui::hidden("action", action))
                    (fields)
                    (ui::textarea("reason", "Razón").max(4000).hint("Al menos diez caracteres."))
                    (ui::submit(button))
                },
            ),
        )
    };
    let conclusions = [Review::Accepted, Review::RejectedMatch, Review::NeedsInformation]
        .map(|review| Choice::new(review.as_str(), review.label()));
    html! {
        (asked_of(desk, task, escalation))
        @if mine && !escalation.material_changed {
            (act("Resolver", EscalationAction::Resolve, "Guardar conclusión", html! {
                p.muted { "Al responder participas en la preparación del caso, así que la aprobación le toca a otra persona." }
                (ui::radios("review", "Tu conclusión", &conclusions, ""))
                (ui::textarea("receipt", "Qué lo demuestra").max(4000))
            }))
        }
        @if escalation.material_changed && caller.can("case:write") {
            (act("Actualizar lo que se revisa", EscalationAction::Rebase, "Actualizar", html! {
                p { "La evidencia cambió después de pedir la revisión. Actualízala para que se revise lo que hay ahora." }
            }))
        }
        @if caller.can("case:write") {
            (act("Pasarla a otra persona", EscalationAction::Reassign, "Cambiar persona", html! {
                (ui::select("assignee", "Quién la revisa", reviewers(desk, caller)))
                (ui::date("due_date", "Para cuándo").between(Some(time::today()), None::<NaiveDate>))
            }))
            (act("Cancelar la revisión", EscalationAction::Cancel, "Cancelar revisión", html! {}))
        }
    }
}

fn asked_of(sheet: &Sheet, task: &Task, escalation: &Escalation) -> Html {
    let day = task.due_date.map(|day| time::due(day, time::today()));
    ui::note(
        if escalation.material_changed { Tone::Warn } else { Tone::Review },
        &format!("La revisa {}", sheet.names.of(&task.owner)),
        html! {
            p { (escalation.reason) }
            p.muted {
                "La pidió " (sheet.names.of(&escalation.requested_by)) " el " (time::moment(escalation.requested_at))
                @if let Some(day) = day { ". " (day) }
            }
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
    review: Review,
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
struct AskForm {
    revision: i64,
    check: Identifier,
    assignee: Identifier,
    due_date: NaiveDate,
    reason: Str<10, 4000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ChangeForm {
    revision: i64,
    action: EscalationAction,
    reason: Str<10, 4000>,
    assignee: Option<Identifier>,
    due_date: Option<NaiveDate>,
    review: Option<Review>,
    #[serde(default)]
    receipt: Note,
}
unchecked!(AddCheck, ReviewForm, ApplyForm, AskForm, ChangeForm);

fn gone() -> Error {
    Error::missing("CHECK_NOT_FOUND", "Esa verificación ya no está en el caso.")
}

async fn add(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<AddCheck>,
) -> Out<Response> {
    let id = crate::short_id("check-", &json!([case, key.as_str()]))?;
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let check = ReviewCheck::new(id, form.label, form.required);
            content.checks.try_push(check).map_err(crate::full("verificaciones"))
        })
    })?;
    Ok(back(&case, "verificaciones", "Verificación agregada"))
}

async fn review(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<ReviewForm>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let mut checks = content.checks.as_mut_slice().iter_mut();
            let check = checks.find(|check| *check.check_id == *id).ok_or_else(gone)?;
            if check.processing != Processing::Calculated {
                check.execution = form.execution.unwrap_or(check.execution);
                check.outcome = form.outcome.unwrap_or(check.outcome);
                check.provenance = form.provenance.unwrap_or(check.provenance);
                check.evidence_ids = List::new(form.evidence).map_err(crate::full("evidencias"))?;
            }
            check.identity = form.identity;
            check.review = form.review;
            check.rationale = form.rationale;
            check.receipt = form.receipt;
            check.valid_until = form.valid_until;
            Ok(())
        })
    })?;
    Ok(back(&case, "verificaciones", "Revisión guardada"))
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

async fn escalate(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<AskForm>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        if let Some(done) = cases.repeated(tx, &key, &case, form.revision)? {
            return Ok(done);
        }
        let work = cases.get(tx, &case, None)?;
        crate::same_version(work.revision, form.revision)?;
        let check = work.content.find_check(&form.check).ok_or_else(gone)?;
        let body = RequestEscalation {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            check_sha256: digest_of(check)?,
            check_id: form.check,
            assignee: form.assignee,
            due_date: form.due_date,
            reason: form.reason,
        };
        cases.escalate(tx, &case, &body, &key)
    })?;
    Ok(back(&case, "verificaciones", "Revisión pedida"))
}

async fn change(
    caller: Caller,
    Path((case, task)): Path<(String, String)>,
    Form(key, form): Form<ChangeForm>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let action = form.action;
    caller.write(|tx| {
        if let Some(done) = cases.repeated(tx, &key, &case, form.revision)? {
            return Ok(done);
        }
        let work = cases.get(tx, &case, None)?;
        crate::same_version(work.revision, form.revision)?;
        let body = ChangeEscalation {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            action,
            reason: form.reason,
            assignee: form.assignee,
            due_date: form.due_date,
            review: form.review,
            receipt: form.receipt,
        };
        body.check()?;
        cases.change_escalation(tx, &case, &task, &body, &key)
    })?;
    let message = match action {
        EscalationAction::Resolve => "Conclusión guardada",
        EscalationAction::Cancel => "Revisión cancelada",
        EscalationAction::Reassign => "Revisión asignada a otra persona",
        EscalationAction::Rebase => "Revisión actualizada",
    };
    Ok(back(&case, "verificaciones", message))
}
