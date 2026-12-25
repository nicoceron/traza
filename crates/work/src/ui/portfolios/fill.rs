//! Companies that enter a portfolio: at the start or later, by their number, name or case.

use std::collections::HashSet;

use chrono::NaiveDate;
use serde::Deserialize;
use traza_cases::Cases;
use traza_kit::{Error, List, Result, Str, error::explain, fmt, unchecked};
use traza_web::{
    Caller, Form, Out, Page, Path, Query, Response, axum::response::IntoResponse as _, html,
    redirect_with, ui,
};

use super::{MOST, NEW, change, count, morning, place, terms};
use crate::{
    batch::{
        self,
        intake::{Fate, Plan, Row, Written, lines, plan, sized},
    },
    portfolio::{self, Content, Member, Portfolio, Short},
    said::{self, Said},
    store::WRITE,
    ui::{PORTFOLIOS, inner, new_batch::REVIEW},
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct From {
    /// Batch whose companies start the portfolio.
    lote: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Create {
    title: Short,
    owner: Short,
    relationship: Short,
    next_review: Option<NaiveDate>,
    #[serde(default)]
    companies: String,
    #[serde(default, rename = "case[]")]
    cases: Vec<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Add {
    version: i64,
    owner: Short,
    relationship: Short,
    next_review: Option<NaiveDate>,
    companies: String,
}
unchecked!(From, Create, Add);

pub(super) async fn new(caller: Caller, Query(from): Query<From>) -> Out<Page> {
    caller.require(WRITE)?;
    let cases = caller.get::<Cases>();
    let (everybody, title, found) = caller.read(|tx| {
        let (title, found) = match &from.lote {
            Some(id) => {
                let batch = batch::saved(tx, id)?;
                (batch.title.clone(), said::many(tx, cases, distinct(batch.cases()))?)
            }
            None => (String::new(), Vec::new()),
        };
        Ok((tx.people()?, title, found))
    })?;
    let choices = found.iter().map(|said| ui::Choice::new(&said.case_id, named(said)));
    let choices: Vec<_> = choices.collect();
    let chosen: Vec<&str> = found.iter().map(|said| said.case_id.as_str()).collect();
    let text =
        ui::textarea("companies", if found.is_empty() { "Empresas" } else { "Otras empresas" });
    Ok(inner("Crear un portafolio", PORTFOLIOS).body(html! {
        div.narrow {
            (ui::form(NEW, html! {
                (ui::text("title", "Nombre").value(&title).max(160))
                (terms(&everybody, &caller.viewer.principal, "", None))
                @if !choices.is_empty() { (ui::multi("case[]", "Empresas", &choices, &chosen)) }
                (text.optional().hint("Una por línea, con su NIT, su nombre o el código de su caso."))
                (ui::submit("Crear el portafolio"))
            }))
        }
    }))
}

fn named(said: &Said) -> String {
    match &said.nit {
        Some(nit) => format!("{}, NIT {nit}", said.company),
        None => said.company.clone(),
    }
}

fn distinct(ids: Vec<&str>) -> Vec<&str> {
    let mut seen = HashSet::new();
    ids.into_iter().filter(|id| seen.insert(*id)).collect()
}

/// What somebody wrote, looked up. Companies without a case cannot enter a portfolio yet.
async fn look(caller: &Caller, text: &str) -> Result<Option<Plan>> {
    let written: Vec<Written> = lines(text).into_iter().map(Written::new).collect();
    if written.is_empty() {
        return Ok(None);
    }
    sized(written.len(), "companies")?;
    plan(caller, &written, None).await.map(Some)
}

/// The case of a row that can enter: also one that could not be reviewed by itself today.
fn case_of(row: &Row) -> Option<&str> {
    match &row.fate {
        Fate::Case { case, .. } | Fate::Out(_, Some(case)) => Some(case),
        _ => None,
    }
}

/// Adds the companies that are not there yet.
fn joined(
    members: &mut List<Member, MOST>,
    cases: impl IntoIterator<Item = String>,
    model: impl Fn(Short) -> Member,
) -> Result<usize> {
    let mut added = 0;
    for case in cases {
        if members.iter().any(|member| *member.case_id == *case) {
            continue;
        }
        let full = |_| {
            Error::invalid(
                "PORTFOLIO_FULL",
                "Un portafolio tiene hasta 100 empresas. Divídelo en dos.",
            )
            .on("companies")
        };
        members.try_push(model(Str::clip(&case))).map_err(full)?;
        added += 1;
    }
    Ok(added)
}

pub(super) async fn create(caller: Caller, Form(key, form): Form<Create>) -> Out<Response> {
    caller.require(WRITE)?;
    let plan = look(&caller, &form.companies).await?;
    let found = plan.iter().flat_map(|plan| &plan.rows).filter_map(case_of).map(str::to_owned);
    let mut members = List::default();
    let next_review = form.next_review.map(morning);
    joined(&mut members, form.cases.iter().cloned().chain(found), |case_id| Member {
        case_id,
        owner: form.owner.clone(),
        relationship: form.relationship.clone(),
        tags: List::default(),
        next_review,
    })?;
    let content = Content { title: form.title, owner: form.owner, members };
    let saved = caller.write(|tx| portfolio::create(tx, &content, &key))?;
    Ok(entered(&saved, plan.as_ref(), format!("Portafolio creado con {}", count(&saved))))
}

pub(super) async fn add(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Add>,
) -> Out<Response> {
    caller.require(WRITE)?;
    let plan = look(&caller, &form.companies).await?;
    let found = plan.iter().flat_map(|plan| &plan.rows).filter_map(case_of).map(str::to_owned);
    let found: Vec<String> = found.collect();
    let mut added = 0;
    let saved = change(&caller, &id, form.version, &key, |content| {
        added = joined(&mut content.members, found, |case_id| Member {
            case_id,
            owner: form.owner.clone(),
            relationship: form.relationship.clone(),
            tags: List::default(),
            next_review: form.next_review.map(morning),
        })?;
        Ok(())
    })?;
    let said = fmt::count(added as i64, "empresa agregada", "empresas agregadas");
    Ok(entered(&saved, plan.as_ref(), said))
}

/// Goes to the portfolio, or says first which companies could not enter and what to do.
fn entered(saved: &Portfolio, plan: Option<&Plan>, said: String) -> Response {
    let rows = plan.iter().flat_map(|plan| &plan.rows);
    let out: Vec<&Row> = rows
        .filter(|row| case_of(row).is_none() && !matches!(row.fate, Fate::Repeated(_)))
        .collect();
    let back = place(&saved.portfolio_id);
    if out.is_empty() {
        return redirect_with(back, said);
    }
    let (new, others): (Vec<_>, Vec<_>) =
        out.into_iter().partition(|row| matches!(row.fate, Fate::New(_)));
    inner(saved.content.title.as_str(), PORTFOLIOS)
        .lead(said)
        .actions(ui::main_btn(&back, "Ver el portafolio"))
        .body(html! {
            @if !new.is_empty() {
                section {
                    h2 { "Todavía no tienen un caso" }
                    ul { @for row in &new { li { (row.name.as_deref().unwrap_or(&row.written.text)) } } }
                    p { "Revísalas una vez para abrirles un caso y luego agrégalas." }
                    (ui::form(REVIEW, html! {
                        @for row in &new { (ui::hidden("row[]", &row.written.text)) (ui::hidden("chosen[]", "")) }
                        (ui::submit("Revisar estas empresas"))
                    }))
                }
            }
            @if !others.is_empty() {
                section {
                    h2 { "No supimos cuáles son" }
                    (ui::facts_lines(others.iter().map(|row| (&row.written.text, html! { (reason(row)) }))))
                }
            }
        })
        .into_response()
}

fn reason(row: &Row) -> &'static str {
    match &row.fate {
        Fate::Choose(_) => "Varias empresas se llaman así. Escribe su NIT.",
        Fate::Out(code, _) => explain(code).unwrap_or("No se pudo buscar."),
        _ => "",
    }
}
