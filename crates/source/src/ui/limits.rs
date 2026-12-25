//! Limits on what the workspace spends each month: setting, changing and removing them.

use serde::Deserialize;
use traza_db::{Key, Names};
use traza_kit::{Check, Error, Identifier, Result, Str, fmt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section},
};

use crate::budget::{self, Budget, MOST, Metric, Scope, SetBudget, Status};

/// Where a person sets the first limit of a kind.
pub(super) const NEW: &str = "/usage/limites/nuevo";
/// Versions of a limit on one page.
const TOLD: usize = 10;

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(NEW, new)
        .form("/usage/limites", set)
        .page("/usage/limites/{id}", page)
        .form("/usage/limites/{id}/quitar", remove)
}

pub(super) fn href(id: &str) -> String {
    format!("/usage/limites/{id}")
}

/// What a limit counts, inside a sentence.
pub(super) fn unit(metric: Metric) -> &'static str {
    match metric {
        Metric::Units => "verificaciones completas",
        Metric::Attempts => "intentos",
    }
}

/// `Verificaciones completas de todos`
pub(super) fn name(budget: &Budget, names: &Names) -> String {
    match &budget.credential_id {
        Some(id) => format!("{} de la clave {}", budget.metric.label(), names.of(id)),
        None => format!("{} de todos", budget.metric.label()),
    }
}

fn frame(title: impl Into<String>) -> Page {
    Page::new(title, Section::Settings).crumb("/ajustes", "Ajustes").crumb("/usage", "Consumo")
}

/// What a limit does when it runs out, before anybody sets it.
fn effects() -> Html {
    html! {
        ul {
            li { "Cuando se acaba, Traza no empieza consultas nuevas hasta el mes siguiente o hasta que alguien suba el límite." }
            li { "Las consultas que ya empezaron terminan. Los casos y su evidencia no cambian." }
            li { "Vale desde la próxima consulta y vuelve a cero el primer día de cada mes." }
        }
    }
}

async fn new(caller: Caller) -> Out<Page> {
    caller.require("usage:manage")?;
    let accounts = caller.read(budget::accounts)?;
    let mut who = vec![Choice::new("", "Todo el espacio de trabajo")];
    who.extend(accounts.into_iter().map(|(id, name)| Choice::new(id, format!("La clave {name}"))));
    Ok(frame("Poner un límite").lead("Decide cuánto puede usar el espacio de trabajo cada mes.").body(html! {
        div.narrow .stack {
            (effects())
            (ui::form("/usage/limites", html! {
                @if who.len() > 1 { (scope(who)) }
                (ui::radios("metric", "Qué se cuenta", &[
                    Choice::new(Metric::Units.as_str(), Metric::Units.label()).hint("Solo cuenta lo que termina bien. Repetirlo no suma."),
                    Choice::new(Metric::Attempts.as_str(), Metric::Attempts.label()).hint("Cuenta todo lo que empieza, aunque falle."),
                ], Metric::Units.as_str()))
                (amount("Cantidad por mes", None, "Con cero no empieza ninguna consulta."))
                (reason())
                div.row { button.btn.main type="submit" { "Poner el límite" } (ui::link_btn("/usage", "Volver sin poner nada")) }
            }))
        }
    }))
}

/// Every choice is a real one, so the list has no empty first line.
fn scope(who: Vec<Choice>) -> Html {
    ui::radios("credential_id", "A quién aplica", &who, "")
}

fn amount(label: &str, current: Option<i64>, hint: &str) -> ui::Field {
    ui::number("limit", label).maybe(current).between(Some(0), Some(MOST)).hint(hint)
}

fn reason() -> ui::Field {
    ui::textarea("reason", "Por qué")
        .max(1000)
        .hint("Al menos diez caracteres. Queda en la historia con tu nombre.")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Past {
    /// Continue the history before this version.
    antes: Option<i64>,
}

async fn page(caller: Caller, Path(id): Path<String>, Query(past): Query<Past>) -> Out<Page> {
    let (status, versions, names) = caller.read(|tx| {
        Ok((budget::now(tx, &id)?, budget::history(tx, &id, past.antes, TOLD)?, tx.names()?))
    })?;
    let budget = &status.budget;
    let manages = caller.can("usage:manage");
    let entries: Vec<_> = versions
        .items
        .iter()
        .map(|version| {
            let change = match version.limit {
                Some(limit) => format!("lo dejó en {}", fmt::int(limit)),
                None => "lo quitó".into(),
            };
            let by = names.of(&version.updated_by);
            (version.updated_at, html! { (by) " " (change) }, Some(html! { (version.reason) }))
        })
        .collect();
    Ok(frame(name(budget, &names)).lead(lead(&status)).body(html! {
        div.split {
            div.stack {
                @if manages { (change(&status)) }
                @else { p { "Solo quien administra el espacio de trabajo puede cambiar los límites." } }
                section {
                    h2 { "Historia" }
                    (ui::history(&entries))
                    @if let Some(older) = &versions.next_cursor {
                        div.row { (ui::small_btn(&format!("{}?antes={older}", href(&id)), "Ver cambios anteriores")) }
                    }
                }
            }
            aside.stack { section { h2 { "Cómo funciona" } (effects()) } }
        }
    }))
}

/// `Este mes van 12 de 50 y quedan 38.`
fn lead(status: &Status) -> String {
    let used = fmt::int(status.consumed + status.reserved);
    let unit = unit(status.budget.metric);
    match (status.budget.limit, status.remaining) {
        (Some(limit), Some(left)) => {
            let left = match left {
                0 => format!("no quedan {unit}"),
                1 => "queda 1".into(),
                left => format!("quedan {}", fmt::int(left)),
            };
            format!("Este mes van {used} de {} y {left}.", fmt::int(limit))
        }
        _ => format!("Este límite se quitó. Este mes van {used} {unit}."),
    }
}

fn change(status: &Status) -> Html {
    let budget = &status.budget;
    let used = status.consumed + status.reserved;
    let hint = format!(
        "Este mes van {}. Con ese número o uno menor no empieza ninguna consulta nueva.",
        fmt::int(used)
    );
    let bound = html! {
        (ui::hidden("expected_revision", budget.revision))
        (ui::hidden("metric", budget.metric))
        @if let Some(credential) = &budget.credential_id { (ui::hidden("credential_id", credential)) }
    };
    html! {
        section {
            h2 { @if budget.limit.is_some() { "Cambiarlo" } @else { "Volver a ponerlo" } }
            (ui::form("/usage/limites", html! {
                (bound)
                (amount(match budget.metric {
                    Metric::Units => "Verificaciones por mes",
                    Metric::Attempts => "Intentos por mes",
                }, budget.limit, &hint))
                (reason())
                div.row {
                    button.btn.main type="submit" { @if budget.limit.is_some() { "Cambiar el límite" } @else { "Poner el límite" } }
                    @if budget.limit.is_some() { (ui::button_dialog("quitar", "Quitar el límite", "danger")) }
                }
            }))
        }
        @if budget.limit.is_some() {
            (ui::dialog("quitar", "Quitar el límite", ui::form(&format!("{}/quitar", href(&budget.budget_id)), html! {
                p { "Traza deja de contar cuánto queda y empieza cada consulta que alguien pida. Los demás límites siguen igual." }
                (ui::hidden("expected_revision", budget.revision))
                (reason())
                div.row { button.btn.danger type="submit" { "Quitar el límite" } }
            })))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    expected_revision: Option<i64>,
    /// The key that it applies to. Without one it applies to the whole workspace.
    credential_id: Option<Identifier>,
    metric: Metric,
    limit: i64,
    reason: Str<10, 1000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Removed {
    expected_revision: i64,
    reason: Str<10, 1000>,
}
unchecked!(Past, Wanted, Removed);

async fn set(caller: Caller, Form(key, form): Form<Wanted>) -> Out<Response> {
    let account = form.credential_id.is_some();
    let mut body = SetBudget {
        expected_revision: form.expected_revision,
        scope: if account { Scope::Account } else { Scope::Workspace },
        credential_id: form.credential_id,
        metric: form.metric,
        limit: Some(form.limit),
        reason: form.reason,
    };
    let message = format!("El límite quedó en {}", fmt::int(form.limit));
    match save(&caller, &body, &key, &message) {
        Err(error)
            if body.expected_revision.is_none() && error.is("USAGE_BUDGET_VERSION_CONFLICT") =>
        {
            let id = budget::budget_id(body.scope, body.metric, body.credential_id.as_deref());
            let before = caller.read(|tx| budget::get(tx, &id, None))?;
            // Whoever sets a limit that is already there has to see it first. One that somebody
            // took away can be set again right now.
            if before.limit.is_some() {
                return Ok(redirect_with(
                    href(&id),
                    "Ese límite ya existe. Aquí lo puedes cambiar",
                ));
            }
            body.expected_revision = Some(before.revision);
            Ok(save(&caller, &body, &key, &message)?)
        }
        saved => Ok(saved?),
    }
}

async fn remove(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Removed>,
) -> Out<Response> {
    let budget = caller.read(|tx| budget::get(tx, &id, None))?;
    let credential = budget.credential_id.map(Identifier::new).transpose();
    let body = SetBudget {
        expected_revision: Some(form.expected_revision),
        scope: budget.scope,
        credential_id: credential.map_err(Error::internal)?,
        metric: budget.metric,
        limit: None,
        reason: form.reason,
    };
    Ok(save(&caller, &body, &key, "El límite se quitó")?)
}

fn save(caller: &Caller, body: &SetBudget, key: &Key, message: &str) -> Result<Response> {
    body.check()?;
    let budget = caller.write(|tx| budget::set(tx, body, key))?;
    Ok(redirect_with(href(&budget.budget_id), message))
}
