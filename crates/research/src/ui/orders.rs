//! What a person orders about a run: stop it, go on, ask everything again, and take its records
//! to a case.

use serde::Deserialize;
use traza_cases::{Cases, WorkFilter, ui::back};
use traza_db::Key;
use traza_kit::{
    Check, Digest, Error, Identifier, List, Result, Rule, Str, text::excerpt, time, unchecked,
};
use traza_web::{
    Caller, Form, Html, Out, Path, Response, Routes, html, redirect,
    ui::{self, Choice},
};

use super::{HERE, sheet::Sheet};
use crate::{
    attach::{self, Attach},
    run::{self, Command, Start, work},
};

/// The form that the boxes of the records belong to.
pub const KEEP: &str = "llevar";
/// Cases offered, the latest first.
const CASES: usize = 50;

pub(super) fn routes() -> Routes {
    let below = |what: &str| format!("/investigations/{{id}}/{what}");
    Routes::new()
        .form(&below("cancelar"), cancel)
        .form(&below("retomar"), resume)
        .form(&below("empezar"), start)
        .form(&below("llevar"), take)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Order {
    run: String,
    /// What the person saw, so that two people do not undo each other.
    control: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Again {
    version: i64,
    plan: Digest,
}
unchecked!(Order, Again);

async fn cancel(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Order>,
) -> Out<Response> {
    let body = Command { expected_control_version: form.control };
    caller.write(|tx| run::cancel(tx, &key, &form.run, &body))?;
    Ok(redirect(format!("{HERE}/{id}")))
}

async fn resume(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Order>,
) -> Out<Response> {
    let body = Command { expected_control_version: form.control };
    let run = caller.write(|tx| run::resume(tx, &key, &form.run, &body))?;
    work::soon(&caller, &run);
    Ok(redirect(format!("{HERE}/{id}")))
}

async fn start(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Again>,
) -> Out<Response> {
    let body = Start { plan_version: form.version, plan_sha256: form.plan };
    let run = caller.write(|tx| run::start(tx, &key, &id, &body))?;
    work::soon(&caller, &run);
    Ok(redirect(format!("{HERE}/{id}")))
}

/// The form that takes records to a case, for whoever may change one. `only` is the record of a
/// page about one, and without it the boxes of the table say which.
pub fn keep(caller: &Caller, sheet: &Sheet, only: Option<&str>) -> Result<Option<Html>> {
    let Some(told) = &sheet.told else { return Ok(None) };
    let found = sheet.records().next().is_some();
    if !found || !caller.can("case:write") || !caller.can("case:read") {
        return Ok(None);
    }
    let cases = caller.get::<Cases>();
    let open = caller.read(|tx| cases.revisions(tx, &WorkFilter::default(), None, CASES))?.items;
    let named: Vec<_> = open
        .iter()
        .map(|work| {
            let value = format!("{}@{}", work.case_id, work.revision);
            (value, excerpt(&work.title, 70), work.updated_at)
        })
        .collect();
    let choice = |(value, name, at): &(String, String, traza_kit::At)| {
        let twice = named.iter().filter(|(_, other, _)| other == name).count() > 1;
        let when = if twice { format!(", {}", time::moment(*at)) } else { String::new() };
        Choice::new(value, format!("{name}{when}"))
    };
    let choices: Vec<Choice> = named.iter().map(choice).collect();
    let action = format!("{HERE}/{}/llevar", sheet.saved.investigation_id);
    Ok(Some(html! {
        section {
            h2 { "Llevar a un caso" }
            @if choices.is_empty() {
                p { "Todavía no tienes casos. " a href="/cases" { "Abre uno" } " y guarda ahí lo que encontraste." }
            } @else {
                form.fields id=(KEEP) method="post" action=(action) {
                    (ui::hidden("_key", Key::random().as_str()))
                    (ui::hidden("run", &told.run.run_id))
                    @if let Some(only) = only { (ui::hidden("dato[]", only)) }
                    @else { p { "Marca los registros que sirven. Van tal como se leyeron, con su fuente." } }
                    (ui::select("caso", "Caso", choices))
                    p.hint { "Si el caso ya tenía una decisión, vuelve a quedar pendiente." }
                    (ui::submit("Llevar al caso"))
                }
            }
        }
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Taken {
    run: String,
    /// `case@revision`
    caso: Str<3, 200>,
    #[serde(default, rename = "dato[]")]
    records: Vec<Identifier>,
}

impl Check for Taken {
    fn check(&self) -> Result<(), Rule> {
        // The boxes are in the table, far from the button, so this goes above the form.
        traza_kit::rule!(!self.records.is_empty(), "INVESTIGATION_ATTACH_EMPTY");
        traza_kit::rule!(self.records.len() <= 20, "INVESTIGATION_ATTACH_MANY");
        Ok(())
    }
}

async fn take(
    caller: Caller,
    Path(_): Path<String>,
    Form(key, form): Form<Taken>,
) -> Out<Response> {
    let gone =
        || Error::invalid("INVESTIGATION_PAGE_OLD", "La página ya no es válida. Ábrela de nuevo.");
    let (case, revision) = form.caso.rsplit_once('@').ok_or_else(gone)?;
    let body = Attach {
        case_id: Identifier::new(case).map_err(|_| gone())?,
        expected_case_revision: revision.parse().map_err(|_| gone())?,
        observation_ids: List::new(form.records).map_err(|_| gone())?,
    };
    body.check()?;
    let cases = caller.get::<Cases>();
    let done = caller.write(|tx| attach::attach(tx, cases, &key, &form.run, &body))?;
    let message = match done.attached.len() {
        1 => "Un registro quedó en el caso".to_owned(),
        many => format!("{many} registros quedaron en el caso"),
    };
    Ok(back(&done.case_id, "evidencia", &message))
}
