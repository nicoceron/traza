//! Companies that start to be watched: from a case, a review or a portfolio.

use serde::Deserialize;
use traza_cases::{Cases, ui::href};
use traza_db::{Person, Tx};
use traza_kit::{Error, Result, Str, fmt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Query, Response, axum::response::IntoResponse as _, html, options,
    redirect, redirect_with, ui,
};

use super::{HERE, MOST, NEW, place};
use crate::{
    batch,
    portfolio::{self, Short},
    said::{self, Said},
    store::{self, WRITE},
    ui::{PORTFOLIOS, WATCHES, inner, new_batch, people},
    watch::{self, Pace, Terms},
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct From {
    caso: Option<String>,
    lote: Option<String>,
    portafolio: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Create {
    #[serde(rename = "case[]")]
    cases: Vec<String>,
    pace: Pace,
    owner: Option<Short>,
    /// Where to go afterwards. Only the page of the case asks for it.
    #[serde(default)]
    back: bool,
}
unchecked!(From, Create);

pub(super) fn watch_more() -> String {
    format!("{}?vigilar={}", new_batch::NEW, Pace::Week)
}

/// The address and the title of the page that somebody comes from.
type Origin = Option<(String, String)>;

/// The cases that somebody wants to watch, and what brought them here.
fn wanted(tx: &Tx, from: &From) -> Result<(Vec<String>, Origin)> {
    if let Some(id) = &from.lote {
        let batch = batch::saved(tx, id)?;
        let cases = batch.cases().into_iter().map(str::to_owned).collect();
        return Ok((cases, Some((format!("/work/lotes/{id}"), batch.title))));
    }
    if let Some(id) = &from.portafolio {
        let portfolio = portfolio::saved(tx, id)?;
        let cases = portfolio.cases().into_iter().map(str::to_owned).collect();
        let title = portfolio.content.title.to_string();
        return Ok((cases, Some((format!("{}/{id}", PORTFOLIOS.0), title))));
    }
    Ok((from.caso.clone().into_iter().collect(), None))
}

pub(super) async fn new(caller: Caller, Query(from): Query<From>) -> Out<Response> {
    caller.require(WRITE)?;
    let cases = caller.get::<Cases>();
    let (origin, found, watched, everybody) = caller.read(|tx| {
        let (mut ids, origin) = wanted(tx, &from)?;
        ids.sort_unstable();
        ids.dedup();
        let watched =
            watch::of_cases(tx, &ids.iter().map(String::as_str).collect::<Vec<_>>(), MOST)?;
        let new =
            ids.iter().filter(|id| watched.iter().all(|watch| *watch.content.case_id != ***id));
        let found = said::many(tx, cases, new.map(String::as_str))?;
        Ok((origin, found, watched, tx.people()?))
    })?;
    if from.caso.is_none() && origin.is_none() {
        return Ok(redirect(watch_more()));
    }
    let mut page = inner("Vigilar empresas", WATCHES);
    if let Some((href, title)) = &origin {
        page = page.crumb(href, title);
    }
    Ok(page.body(html! {
        @if !watched.is_empty() {
            p { (fmt::count(watched.len() as i64, "empresa de esta lista ya se vigila", "empresas de esta lista ya se vigilan")) "." }
        }
        @if found.is_empty() {
            p { a href=(HERE) { "Ver las empresas vigiladas" } }
        } @else {
            div.narrow { (form(&caller, &found, &everybody)) }
        }
    }).into_response())
}

fn form(caller: &Caller, found: &[Said], everybody: &[Person]) -> Html {
    let count = fmt::count(found.len() as i64, "empresa", "empresas");
    let choices: Vec<_> =
        found.iter().map(|said| ui::Choice::new(&said.case_id, &said.company)).collect();
    let chosen: Vec<&str> = found.iter().map(|said| said.case_id.as_str()).collect();
    ui::form(
        NEW,
        html! {
            (ui::select("pace", "Leer sus listas", options!(Pace)).value(Pace::Week))
            (ui::select("owner", "A cargo de", people(everybody)).value(&caller.viewer.principal).hint("Los cambios le llegan a esta persona."))
            @if found.len() > 1 { (ui::multi("case[]", &format!("Las {count}"), &choices, &chosen)) }
            @else { @for said in found { (ui::hidden("case[]", &said.case_id)) p { "Se va a vigilar " (said.company) "." } } }
            (ui::submit("Empezar a vigilar"))
        },
    )
}

pub(super) async fn create(caller: Caller, Form(key, form): Form<Create>) -> Out<Response> {
    let cases = caller.get::<Cases>();
    if form.cases.is_empty() {
        return Err(Error::validation(Some("case[]".into()), "BATCH_ROWS_REQUIRED").into());
    }
    let owner = form.owner.as_ref().map_or(caller.viewer.principal.as_str(), Str::as_str);
    let asked = (&form.cases, form.pace, owner);
    let (tenant, made): (String, Vec<String>) = caller.write(|tx| {
        let tenant = store::scope(tx, WRITE)?.to_owned();
        let made = tx.once(&key, "watch.follow", &asked, || {
            let mut made = Vec::new();
            for id in &form.cases {
                let work = cases.get(tx, id, None)?;
                let terms = Terms::new(owner, form.pace.hours());
                made.extend(watch::follow(tx, cases, &work, &terms)?.map(|watch| watch.watch_id));
            }
            Ok(made)
        })?;
        Ok((tenant, made))
    })?;
    watch::schedule::soon(&caller, tenant);
    let said = match made.len() {
        0 => "Ya se vigilaba".to_owned(),
        1 => "Ahora se vigila".to_owned(),
        many => format!("Ahora se vigilan {many} empresas"),
    };
    let to = match (&form.cases[..], &made[..]) {
        ([case], _) if form.back => href(case, "verificaciones"),
        (_, [watch]) => place(watch),
        _ => HERE.into(),
    };
    Ok(redirect_with(to, said))
}
