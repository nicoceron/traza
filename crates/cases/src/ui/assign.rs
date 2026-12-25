//! Handing several cases to another person at once, from any list of cases.

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_db::{Key, Names, Person};
use traza_kit::{Digest, Error, Identifier, List, fmt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Req, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section, Tone},
};

use super::{href, people};
use crate::{
    Cases,
    assign::{AssignmentPreview, ConfirmAssignment, Selected},
};

pub(super) fn routes() -> Routes {
    Routes::new().form("/cases/asignar", preview).form("/cases/asignar/confirmar", assign)
}

/// Lists an action can return to.
const LISTS: [(&str, &str, Section); 2] =
    [("/cases", "Casos", Section::Cases), ("/review-queue", "Por revisar", Section::Review)];

fn list_of(back: &str) -> &'static (&'static str, &'static str, Section) {
    let path = back.split('?').next().unwrap_or_default();
    LISTS.iter().find(|list| list.0 == path).unwrap_or(&LISTS[0])
}

/// The first page of the list a person was looking at, with its filters.
pub(super) fn place(back: &str) -> String {
    let (path, ..) = list_of(back);
    let query = back.split_once('?').map_or("", |parts| parts.1);
    let kept = url::form_urlencoded::parse(query.as_bytes()).filter(|(name, _)| name != "cursor");
    let query = url::form_urlencoded::Serializer::new(String::new()).extend_pairs(kept).finish();
    if query.is_empty() { (*path).into() } else { format!("{path}?{query}") }
}

/// Carries the current list through a form, for [`place`].
pub(super) fn here() -> Html {
    let address = Req::current().map(|req| format!("{}?{}", req.path, req.query));
    ui::hidden("volver", address.unwrap_or_default())
}

/// A box that marks a case, with the exact version on screen.
pub(super) fn tick(case: &str, revision: i64, sha256: &str, title: &str) -> Html {
    html! {
        input type="checkbox" name="case" value=(format!("{case}|{revision}|{sha256}")) aria-label={ "Marcar " (title) };
    }
}

fn takers(team: &[Person]) -> Vec<Choice> {
    people(team, |person| person.can("case:write"))
}

/// Whether the team has someone else to hand a case to.
pub(super) fn others(team: &[Person]) -> bool {
    takers(team).len() > 1
}

/// A list whose marked cases can go to someone else.
pub(super) fn selectable(list: Html, team: &[Person]) -> Html {
    html! {
        form.stack method="post" action="/cases/asignar" {
            input type="hidden" name="_key" value=(Key::random().as_str());
            (here())
            (list)
            div.row.end {
                (ui::select("target", "Pasar los marcados a", takers(team)))
                button.btn type="submit" { "Revisar el cambio" }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Marked {
    target: Identifier,
    #[serde(default)]
    case: Vec<String>,
    #[serde(default)]
    volver: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Confirmed {
    target: Identifier,
    preview: Digest,
    #[serde(default)]
    case: Vec<String>,
    #[serde(default)]
    volver: String,
}
unchecked!(Marked, Confirmed);

/// The marked cases with the exact version that was on screen, in a stable order.
fn marked(cases: &[String]) -> traza_kit::Result<List<Selected, 50>> {
    let nothing = || Error::validation(Some("case".into()), "ASSIGNMENT_SELECTION_REQUIRED");
    let mut items = BTreeMap::new();
    for text in cases {
        let mut parts = text.split('|');
        let item = (|| {
            Some(Selected {
                case_id: Identifier::new(parts.next()?).ok()?,
                revision: parts.next()?.parse().ok()?,
                sha256: Digest::new(parts.next()?).ok()?,
            })
        })();
        let item = item.ok_or_else(nothing)?;
        items.insert(item.case_id.to_string(), item);
    }
    if items.is_empty() {
        return Err(nothing());
    }
    List::new(items.into_values().collect())
        .map_err(|code| Error::validation(Some("case".into()), code))
}

async fn preview(caller: Caller, Form(_, form): Form<Marked>) -> Out<Page> {
    let items = marked(&form.case)?;
    let (preview, names) = caller.read(|tx| {
        let cases = caller.get::<Cases>();
        Ok((cases.preview_assignment(tx, &form.target, &items)?, tx.names()?))
    })?;
    let (_, name, section) = list_of(&form.volver);
    Ok(Page::new("Pasar casos a otra persona", *section)
        .crumb(place(&form.volver), *name)
        .body(confirm(&preview, &names, &form)))
}

fn confirm(preview: &AssignmentPreview, names: &Names, form: &Marked) -> Html {
    let target = names.of(&preview.target_owner);
    html! {
        section.narrow.stack {
            h2 { (fmt::count(preview.items.len() as i64, "caso pasa", "casos pasan")) " a " (target) }
            (ui::table(["Caso", "Hoy a cargo de"]).label("Casos que cambian de persona").rows(preview.items.iter().map(|item| {
                vec![ui::cell(html! { a href=(href(&item.case_id, "")) { (item.title) } }), names.of(&item.owner).into()]
            })))
            (ui::note(Tone::Info, "", "Solo cambia la persona a cargo. Las decisiones y revisiones quedan como están."))
            (ui::form("/cases/asignar/confirmar", html! {
                (ui::hidden("target", &preview.target_owner))
                (ui::hidden("preview", &preview.sha256))
                (ui::hidden("volver", &form.volver))
                @for case in &form.case { (ui::hidden("case", case)) }
                div.row {
                    button.btn.main type="submit" { "Pasar los casos" }
                    (ui::link_btn(&place(&form.volver), "Volver sin cambiar"))
                }
            }))
        }
    }
}

async fn assign(caller: Caller, Form(key, form): Form<Confirmed>) -> Out<Response> {
    let body = ConfirmAssignment {
        target_owner: form.target,
        items: marked(&form.case)?,
        preview_sha256: form.preview,
    };
    let receipt = caller.write(|tx| caller.get::<Cases>().assign(tx, &body, &key))?;
    let done = fmt::count(receipt.items.len() as i64, "caso asignado", "casos asignados");
    Ok(redirect_with(place(&form.volver), done))
}
