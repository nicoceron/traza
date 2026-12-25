//! One portfolio: its companies, what the lists say of each and who watches them.

use std::collections::{BTreeSet, HashSet};

use chrono::NaiveDate;
use serde::Deserialize;
use traza_cases::{Cases, ui::href};
use traza_db::{Names, Person, Tx};
use traza_kit::{At, Error, List, Result, Str, text::fold, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, html, redirect, redirect_with,
    ui::{self, Column, Mark},
};

use super::{MOST, change, count, morning, place, review_day, terms};
use crate::{
    portfolio::{self, Member, Portfolio, Short},
    said::{self, Said},
    store::{self, WRITE},
    ui::{PORTFOLIOS, button, inner, new_batch::REVIEW, people, review::by_hand, watches, words},
    watch::{self, Watch},
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Rename {
    version: i64,
    title: Short,
    owner: Short,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Save {
    version: i64,
    owner: Short,
    relationship: Short,
    next_review: Option<NaiveDate>,
    #[serde(default)]
    tags: Str<0, 1000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Remove {
    version: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Shown {
    /// Only the companies of one group.
    grupo: Option<String>,
}
unchecked!(Rename, Save, Remove, Shown);

/// Everything that the page of a portfolio draws.
struct Sheet {
    portfolio: Portfolio,
    said: Vec<Said>,
    watches: Vec<Watch>,
    names: Names,
    people: Vec<Person>,
}

impl Sheet {
    fn open(tx: &Tx, cases: &Cases, id: &str) -> Result<Self> {
        let portfolio = portfolio::saved(tx, id)?;
        let ids = portfolio.cases();
        Ok(Self {
            said: said::many(tx, cases, ids.iter().copied())?,
            watches: watch::of_cases(tx, &ids, MOST * 4)?,
            names: tx.names()?,
            people: tx.people()?,
            portfolio,
        })
    }

    fn said(&self, member: &Member) -> Option<&Said> {
        self.said.iter().find(|said| said.case_id == *member.case_id)
    }

    fn watch(&self, member: &Member) -> Option<&Watch> {
        self.watches.iter().find(|watch| watch.content.case_id == member.case_id)
    }
}

pub(super) async fn one(
    caller: Caller,
    Path(id): Path<String>,
    Query(shown): Query<Shown>,
) -> Out<Page> {
    let sheet = caller.read(|tx| Sheet::open(tx, caller.get::<Cases>(), &id))?;
    let writes = caller.can(WRITE);
    let content = &sheet.portfolio.content;
    let unwatched = sheet
        .said
        .iter()
        .any(|said| sheet.watches.iter().all(|watch| *watch.content.case_id != *said.case_id));
    let (lists, closed) = by_hand(&caller, &sheet.said);
    let groups: BTreeSet<&str> = content
        .members
        .iter()
        .flat_map(|member| member.tags.iter())
        .map(|tag| tag.as_str())
        .collect();
    let lead =
        format!("{}, a cargo de {}", count(&sheet.portfolio), sheet.names.of(&content.owner));
    Ok(inner(content.title.as_str(), PORTFOLIOS)
        .lead(lead)
        .actions(html! {
            @if writes {
                @if !sheet.said.is_empty() && caller.can("case:create") { (all_now(&sheet)) }
                @if unwatched { (ui::btn(&format!("/work/seguimientos/nuevo?portafolio={id}"), "Vigilar las que faltan")) }
                (ui::button_dialog("agregar", "Agregar empresas", ""))
                (ui::button_dialog("cambiar", "Cambiar nombre", ""))
            }
        })
        .body(html! {
            @if content.members.is_empty() {
                (ui::empty("Este portafolio está vacío", "Agrega las empresas por su NIT o su nombre.", html! {}))
            } @else {
                @if !groups.is_empty() {
                    @let options: Vec<_> = std::iter::once((None, "Todas".to_owned())).chain(groups.iter().map(|group| (Some(*group), (*group).to_owned()))).collect();
                    (ui::chips("grupo", shown.grupo.as_deref(), &options))
                }
                (table(&sheet, shown.grupo.as_deref(), &closed, writes))
                (lists)
            }
            @if writes { (dialogs(&sheet)) }
        }))
}

/// Reviews every company of the portfolio, after seeing what would happen.
fn all_now(sheet: &Sheet) -> Html {
    ui::form(
        REVIEW,
        html! {
            (ui::hidden("title", &sheet.portfolio.content.title))
            @for said in &sheet.said { (ui::hidden("row[]", &said.case_id)) (ui::hidden("chosen[]", "")) }
            button.btn.main type="submit" { "Revisar todas ahora" }
        },
    )
}

fn table(sheet: &Sheet, group: Option<&str>, by_hand: &[&str], writes: bool) -> Html {
    let members = sheet.portfolio.content.members.iter();
    let members = members.filter(|member| {
        group.is_none_or(|group| member.tags.iter().any(|tag| tag.as_str() == group))
    });
    let mut columns: Vec<Column> =
        ["Empresa", "A cargo de", "Próxima revisión", "Qué dicen las listas", "Vigilancia"]
            .map(Column::new)
            .into();
    if writes {
        columns.push(Column::fit(""));
    }
    let table = ui::table(columns).label("Empresas del portafolio").rows(members.map(|member| {
        let said = sheet.said(member);
        let edit = format!("{}/{}", place(&sheet.portfolio.portfolio_id), member.case_id);
        let mut row = vec![
            ui::cell(html! {
                @match said {
                    Some(said) => {
                        a href=(href(&said.case_id, "")) { (said.company) }
                        @if let Some(nit) = &said.nit { small { "NIT " (nit) } }
                    }
                    None => span.muted { "Un caso que no puedes abrir" }
                }
                small { (member.relationship) }
            }),
            ui::cell(sheet.names.of(&member.owner)),
            ui::cell(review_day(member.next_review)),
            ui::cell(html! { @if let Some(said) = said { (words::verdict(said, by_hand)) } }),
            ui::cell(match sheet.watch(member) {
                Some(watch) => html! {
                    a href=(watches::place(&watch.watch_id)) { (words::activity(watch.activity)) }
                    small { (words::every(watch.content.interval_hours)) }
                },
                None => ui::mark(Mark::Stop, "Nadie la vigila"),
            }),
        ];
        if writes {
            row.push(ui::cell(html! { a href=(edit) { "Cambiar" } }));
        }
        row
    }));
    html! { (table) }
}

fn dialogs(sheet: &Sheet) -> Html {
    let portfolio = &sheet.portfolio;
    let content = &portfolio.content;
    let place = place(&portfolio.portfolio_id);
    let usual = content.members.iter().last().map(|member| member.relationship.as_str());
    html! {
        (ui::dialog("agregar", "Agregar empresas", ui::form(&format!("{place}/agregar"), html! {
            (ui::hidden("version", portfolio.version))
            (ui::textarea("companies", "Empresas").hint("Una por línea, con su NIT, su nombre o el código de su caso."))
            (terms(&sheet.people, &content.owner, usual.unwrap_or_default(), None))
            (ui::submit("Agregar"))
        })))
        (ui::dialog("cambiar", "Cambiar el portafolio", ui::form(&place, html! {
            (ui::hidden("version", portfolio.version))
            (ui::text("title", "Nombre").value(&content.title).max(160))
            (ui::select("owner", "A cargo de", people(&sheet.people)).value(&content.owner))
            (ui::submit("Guardar"))
        })))
    }
}

pub(super) async fn rename(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Rename>,
) -> Out<Response> {
    change(&caller, &id, form.version, &key, |content| {
        content.title = form.title;
        content.owner = form.owner;
        Ok(())
    })?;
    Ok(redirect_with(place(&id), "Portafolio guardado"))
}

pub(super) async fn member(caller: Caller, Path((id, case)): Path<(String, String)>) -> Out<Page> {
    caller.require(WRITE)?;
    let sheet = caller.read(|tx| Sheet::open(tx, caller.get::<Cases>(), &id))?;
    let portfolio = &sheet.portfolio;
    let member = portfolio.content.members.iter().find(|member| *member.case_id == *case);
    let member = member.ok_or_else(store::missing)?;
    let title = sheet.said(member).map_or("Un caso que no puedes abrir", |said| &said.company);
    let tags: Vec<&str> = member.tags.iter().map(|tag| tag.as_str()).collect();
    let action = format!("{}/{case}", place(&id));
    Ok(inner(title, PORTFOLIOS).crumb(place(&id), portfolio.content.title.as_str()).body(html! {
        div.narrow.stack {
            (ui::form(&action, html! {
                (ui::hidden("version", portfolio.version))
                (terms(&sheet.people, &member.owner, &member.relationship, member.next_review))
                (ui::text("tags", "Grupos").value(tags.join(", ")).optional().max(1000).hint("Separados por comas. Sirven para ver solo una parte del portafolio."))
                (ui::submit("Guardar"))
            }))
            (button(&format!("{action}/quitar"), ui::hidden("version", portfolio.version), "Quitar del portafolio", "danger"))
        }
    }))
}

/// Groups as somebody wrote them, once each.
fn groups(text: &str) -> Result<List<Str<1, 80>, 20>> {
    let mut seen = HashSet::new();
    let words = text.split(',').map(str::trim).filter(|word| !word.is_empty());
    let words: Vec<Str<1, 80>> =
        words.filter(|word| seen.insert(fold(word))).map(Str::clip).collect();
    List::new(words).map_err(|_| {
        Error::invalid("PORTFOLIO_TAGS_BOUND", "Una empresa puede estar hasta en 20 grupos.")
            .on("tags")
    })
}

pub(super) async fn save(
    caller: Caller,
    Path((id, case)): Path<(String, String)>,
    Form(key, form): Form<Save>,
) -> Out<Response> {
    let tags = groups(&form.tags)?;
    change(&caller, &id, form.version, &key, |content| {
        let members = content.members.as_mut_slice().iter_mut();
        let member = members.into_iter().find(|member| *member.case_id == *case);
        let member = member.ok_or_else(store::missing)?;
        // The hour of a date that nobody changed stays as it was.
        if member.next_review.map(At::local_date) != form.next_review {
            member.next_review = form.next_review.map(morning);
        }
        member.owner = form.owner;
        member.relationship = form.relationship;
        member.tags = tags;
        Ok(())
    })?;
    Ok(redirect_with(place(&id), "Guardado"))
}

pub(super) async fn remove(
    caller: Caller,
    Path((id, case)): Path<(String, String)>,
    Form(key, form): Form<Remove>,
) -> Out<Response> {
    change(&caller, &id, form.version, &key, |content| {
        content.members.retain(|member| *member.case_id != *case);
        Ok(())
    })?;
    Ok(redirect(place(&id)))
}
