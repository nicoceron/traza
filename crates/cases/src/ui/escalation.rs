//! Asking another person to review a check, and what they answer.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_db::{Key, Tx};
use traza_kit::{Check, Identifier, Note, Result, Str, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Path, Response, Routes, html,
    ui::{self, Choice, Tone},
};

use super::{
    Sheet, back,
    checks::{find, gone, same_company, valid_until},
    desk::Desk,
    people,
    words::check_place,
};
use crate::{
    Cases, digest_of,
    escalation::{ChangeEscalation, Escalation, EscalationAction, RequestEscalation},
    work::{Identity, Review, ReviewCheck, Revision, Task},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .form("/cases/{case}/escaladas", escalate)
        .form("/cases/{case}/escaladas/{task}", change)
}

/// Who can review, besides the people who cannot take this one.
fn reviewers(sheet: &Sheet, besides: &[&str]) -> Vec<Choice> {
    people(&sheet.people, |person| {
        !besides.contains(&&*person.principal_id)
            && ["case:read", "case:write", "case:review"].iter().all(|need| person.can(need))
    })
}

pub(super) fn ask(desk: &Desk, check: &ReviewCheck, caller: &Caller) -> Html {
    let reviewers = reviewers(desk, &[&caller.viewer.principal]);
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

pub(super) fn requested(desk: &Desk, task: &Task, check: &ReviewCheck, caller: &Caller) -> Html {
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
        @if mine {
            (act("Resolver", EscalationAction::Resolve, "Guardar conclusión", html! {
                p.muted { "Al responder participas en la preparación del caso, así que la aprobación le toca a otra persona." }
                (ui::radios("review", "Tu conclusión", &conclusions, ""))
                (same_company(check))
                (valid_until(check))
                (ui::textarea("receipt", "Qué lo demuestra").max(4000))
            }))
        } @else if escalation.material_changed && caller.can("case:write") {
            (act("Actualizar lo que se revisa", EscalationAction::Rebase, "Actualizar", html! {
                p { "La evidencia cambió después de pedir la revisión. Actualízala para que se revise lo que hay ahora." }
            }))
        }
        @if caller.can("case:write") {
            @let others = reviewers(desk, &[&task.owner, &escalation.requested_by]);
            @if !others.is_empty() {
                (act("Pasarla a otra persona", EscalationAction::Reassign, "Cambiar persona", html! {
                    (ui::select("assignee", "Quién la revisa", others))
                    (ui::date("due_date", "Para cuándo").between(Some(time::today()), None::<NaiveDate>))
                }))
            }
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
            @if escalation.material_changed { p { "Algo cambió después de pedirla. La respuesta será sobre lo que hay ahora." } }
            p.muted {
                "La pidió " (sheet.names.of(&escalation.requested_by)) " el " (time::moment(escalation.requested_at))
                @if let Some(day) = day { ", y " (day) }
                "."
            }
        },
    )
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
    identity: Option<Identity>,
    valid_until: Option<NaiveDate>,
    #[serde(default)]
    receipt: Note,
}
unchecked!(AskForm, ChangeForm);

async fn escalate(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<AskForm>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let place = check_place(&form.check);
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
    Ok(back(&case, &place, "Revisión pedida"))
}

impl ChangeForm {
    /// One command on what the case holds now. Each one takes only the fields it needs.
    fn command(&self, work: &Revision, action: EscalationAction) -> Result<ChangeEscalation> {
        let routes = action == EscalationAction::Reassign;
        let answers = action == EscalationAction::Resolve;
        let body = ChangeEscalation {
            expected_revision: work.revision,
            expected_sha256: work.sha256.clone(),
            action,
            reason: self.reason.clone(),
            assignee: self.assignee.clone().filter(|_| routes),
            due_date: self.due_date.filter(|_| routes),
            review: self.review.filter(|_| answers),
            receipt: if answers { self.receipt.clone() } else { Note::default() },
        };
        body.check()?;
        Ok(body)
    }
}

/// Answers a review with everything the check needs to count. What the reviewer completes changes
/// what they were asked about, so the case first takes that, then what is reviewed now, and at
/// last the conclusion. The first version carries the key, which is how a repeated click finds it.
fn answer(
    tx: &Tx,
    cases: &Cases,
    mut work: Revision,
    task: &str,
    form: &ChangeForm,
    key: &Key,
) -> Result<Revision> {
    let case = work.case_id.clone();
    let shown = work.revision;
    let part = |revision: i64| match revision - shown {
        0 => key.clone(),
        done => key.part(&done.to_string()),
    };
    let asked = |work: &Revision| work.content.task(task).and_then(|task| task.escalation.clone());
    let id = asked(&work).ok_or_else(gone)?.basis.check_id;
    let check = work.content.find_check(&id).ok_or_else(gone)?;
    let identity = form.identity.unwrap_or(check.identity);
    if (identity, form.valid_until) != (check.identity, check.valid_until) {
        work = cases.edit(tx, &case, work.revision, &part(work.revision), |_, content| {
            let check = find(content, &id)?;
            check.identity = identity;
            check.valid_until = form.valid_until;
            Ok(())
        })?;
    }
    if asked(&work).is_some_and(|asked| asked.material_changed) {
        let body = form.command(&work, EscalationAction::Rebase)?;
        work = cases.change_escalation(tx, &case, task, &body, &part(work.revision))?;
    }
    let body = form.command(&work, EscalationAction::Resolve)?;
    cases.change_escalation(tx, &case, task, &body, &part(work.revision))
}

async fn change(
    caller: Caller,
    Path((case, task)): Path<(String, String)>,
    Form(key, form): Form<ChangeForm>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let action = form.action;
    let saved = caller.write(|tx| {
        if let Some(done) = cases.repeated(tx, &key, &case, form.revision)? {
            return Ok(done);
        }
        let work = cases.get(tx, &case, None)?;
        crate::same_version(work.revision, form.revision)?;
        if action == EscalationAction::Resolve {
            return answer(tx, cases, work, &task, &form, &key);
        }
        cases.change_escalation(tx, &case, &task, &form.command(&work, action)?, &key)
    })?;
    let message = match action {
        EscalationAction::Resolve => "Conclusión guardada",
        EscalationAction::Cancel => "Revisión cancelada",
        EscalationAction::Reassign => "Revisión asignada a otra persona",
        EscalationAction::Rebase => "Revisión actualizada",
    };
    let asked = saved.content.task(&task).and_then(|task| task.escalation.as_ref());
    let place = asked.map_or("verificaciones".into(), |asked| check_place(&asked.basis.check_id));
    Ok(back(&case, &place, message))
}
