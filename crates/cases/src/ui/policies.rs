//! Policies: what the workspace demands before trusting a counterparty.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{
    Check, Digest, Error, Identifier, List, Result, Str, Text, text::slug, time, unchecked,
};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options, redirect_with,
    ui::{self, Choice, Item, Mark, Section, Tone},
};

use super::heading;
use crate::{
    Cases,
    policy::{
        Collection, DraftPolicy, Policy, PolicyCheck, PolicyContent, PolicyStatus, Priority,
        PublishPolicy, Requirement, SubjectType, preview,
    },
    screening::{LISTS, READERS, source_name},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/policies", list)
        .page("/policies/nueva", new)
        .form("/policies", create)
        .page("/policies/{id}", show)
        .page("/policies/{id}/editar", edit)
        .form("/policies/{id}", save)
        .form("/policies/{id}/publicar", publish)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paged {
    #[serde(default)]
    cursor: Str<0, 160>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtVersion {
    version: Option<i64>,
}
unchecked!(Paged, AtVersion);

fn status(policy: &Policy) -> Html {
    let mark = if policy.status == PolicyStatus::Published { Mark::Full } else { Mark::Open };
    ui::mark(mark, policy.status.label())
}

async fn list(caller: Caller, Query(paged): Query<Paged>) -> Out<Page> {
    let manages = caller.can("policy:manage");
    let (page, names) = caller.read(|tx| {
        Ok((caller.get::<Cases>().policies(tx, !manages, &paged.cursor, 25)?, tx.names()?))
    })?;
    Ok(Page::new("Políticas de verificación", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead("Una política dice qué hay que verificar de una empresa y cuánto dura cada evidencia.")
        .actions(html! { @if manages { (ui::main_btn("/policies/nueva", "Crear una política")) } })
        .body(html! {
            @if page.items.is_empty() {
                (ui::empty("No hay políticas", "Sin una política publicada nadie puede aprobar una contraparte.", html! {
                    @if manages { (ui::main_btn("/policies/nueva", "Crear una política")) }
                }))
            } @else {
                (heading(page.items.len(), page.next_cursor.is_some(), "política", "políticas"))
                (ui::items(page.items.iter().map(|policy| {
                    let required = policy.content.checks.iter().filter(|c| c.requirement == Requirement::Required).count();
                    Item::new(format!("/policies/{}", policy.policy_id), policy.content.name.as_str())
                        .body(policy.content.purpose.as_str())
                        .meta(status(policy))
                        .meta(format!("Versión {}", policy.revision))
                        .meta(traza_kit::fmt::count(required as i64, "verificación obligatoria", "verificaciones obligatorias"))
                        .meta(names.of(&policy.updated_by))
                })))
                (ui::pager(page.next_cursor.as_deref()))
            }
        }))
}

async fn show(caller: Caller, Path(id): Path<String>, Query(at): Query<AtVersion>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    // Drafts are only for whoever writes policies. Everyone else sees what is in force.
    let manages = caller.can("policy:manage");
    let (policy, versions, names, sources) = caller.read(|tx| {
        let policy = cases.policy(tx, &id, at.version, !manages)?;
        let versions = cases.policy_history(tx, &id, !manages, None, 20)?.items;
        Ok((policy, versions, tx.names()?, cases.sources(tx)?))
    })?;
    let head = versions.first().is_none_or(|newest| newest.revision == policy.revision);
    let manages = manages && head;
    let content = &policy.content;
    Ok(Page::new(content.name.as_str(), Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/policies", "Políticas")
        .lead(content.purpose.as_str())
        .actions(html! {
            @if manages {
                @if policy.status == PolicyStatus::Draft { (ui::button_dialog("publicar", "Publicar", "main")) }
                (ui::btn(&format!("/policies/{id}/editar"), "Editar"))
            }
        })
        .body(html! {
            @if !head { (ui::note(Tone::Info, "", html! { "Esta es una versión anterior. " a href={ "/policies/" (id) } { "Ver la más reciente" } })) }
            div.split {
                section {
                    h2 { "Qué se verifica" }
                    (ui::table(["Verificación", "Exigencia", "Cómo", "Vale"]).label("Qué se verifica").rows(content.checks.iter().map(|check| vec![
                        ui::cell(html! { strong { (check.label) } small { (check.rationale) } }),
                        check.requirement.label().into(),
                        ui::cell(html! { (check.collection.label()) @if let Some(name) = named(check, &sources) { small { (name) } } }),
                        validity(check.freshness_hours).into(),
                    ])))
                }
                aside.stack {
                    section {
                        h2 { "La política" }
                        (ui::facts_lines([
                            ("Estado", status(&policy)),
                            ("Versión", html! { (policy.revision) }),
                            ("Aplica a", html! { (content.subject_type.label()) }),
                            ("País", html! { (content.jurisdiction) }),
                            ("Orden de revisión", html! { (content.priority_rule.label()) }),
                            ("Último cambio", html! { (content.change_reason) }),
                        ]))
                    }
                    section { h2 { "Versiones" } (history(&id, &versions, &names)) }
                }
            }
            @if manages && policy.status == PolicyStatus::Draft { (publishing(&policy)) }
        }))
}

/// The source of a check, when it has a name people know.
fn named<'a>(check: &'a PolicyCheck, sources: &'a [(String, String)]) -> Option<&'a str> {
    match check.collection {
        Collection::Manual => None,
        Collection::Reader => Some(source_name(&check.source_id)),
        Collection::PrivateList => {
            let found = sources.iter().find(|(id, _)| *check.source_id == **id);
            found.map(|(_, name)| name.as_str())
        }
    }
}

fn validity(hours: i64) -> String {
    if hours % 24 == 0 {
        traza_kit::fmt::count(hours / 24, "día", "días")
    } else {
        traza_kit::fmt::count(hours, "hora", "horas")
    }
}

fn history(id: &str, versions: &[Policy], names: &Names) -> Html {
    let rows: Vec<_> = versions
        .iter()
        .enumerate()
        .map(|(at, policy)| {
            // The first is the page without a version, so there are not two of the same one.
            let place = format!("/policies/{id}");
            let place = if at == 0 { place } else { format!("{place}?version={}", policy.revision) };
            let title = html! { a href=(place) { "Versión " (policy.revision) } " de " (names.of(&policy.updated_by)) };
            (policy.updated_at, title, Some(html! { (policy.status.label()) }))
        })
        .collect();
    ui::history(&rows)
}

fn publishing(policy: &Policy) -> Html {
    let view = preview(policy.content.clone());
    ui::dialog(
        "publicar",
        "Publicar esta política",
        ui::form(
            &format!("/policies/{}/publicar", policy.policy_id),
            html! {
                p { "Los casos nuevos podrán aplicarla. Los que ya usan otra versión no cambian solos." }
                ul { @for limit in &view.limitations { li { (limit) } } }
                (ui::hidden("revision", policy.revision))
                (ui::hidden("content", &view.content_sha256))
                (ui::submit("Publicar"))
            },
        ),
    )
}

async fn new(caller: Caller) -> Out<Page> {
    caller.require("policy:manage")?;
    let sources = caller.read(|tx| caller.get::<Cases>().sources(tx))?;
    Ok(Page::new("Crear una política", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb("/policies", "Políticas")
        .lead("Queda como borrador hasta que la publiques.")
        .body(editor("/policies", None, &sources)))
}

async fn edit(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    caller.require("policy:manage")?;
    let cases = caller.get::<Cases>();
    let (policy, sources) =
        caller.read(|tx| Ok((cases.policy(tx, &id, None, false)?, cases.sources(tx)?)))?;
    Ok(Page::new(format!("Editar {}", policy.content.name), Section::Settings)
        .crumb("/policies", "Políticas")
        .crumb(format!("/policies/{id}"), policy.content.name.as_str())
        .lead("Guardar crea un borrador nuevo. La versión publicada sigue vigente mientras tanto.")
        .body(editor(&format!("/policies/{id}"), Some(&policy), &sources)))
}

fn editor(action: &str, policy: Option<&Policy>, sources: &[(String, String)]) -> Html {
    let content = policy.map(|policy| &policy.content);
    let text = |pick: fn(&PolicyContent) -> String| content.map(pick).unwrap_or_default();
    let starters: Vec<PolicyCheck> =
        content.map_or_else(standard, |content| content.checks.to_vec());
    ui::guarded_form(
        action,
        html! {
            @if let Some(policy) = policy { (ui::hidden("revision", policy.revision)) }
            (ui::text("name", "Nombre").value(text(|c| c.name.to_string())).max(200).placeholder("Verificación básica de proveedores"))
            (ui::textarea("purpose", "Para qué sirve").value(text(|c| c.purpose.to_string())).max(1000))
            (ui::select("subject_type", "Aplica a", options!(SubjectType)).value(content.map_or(SubjectType::LegalEntity, |c| c.subject_type)))
            (ui::text("jurisdiction", "País").value(content.map_or("Colombia".into(), |c| c.jurisdiction.to_string())).max(100))
            fieldset {
                legend { "Verificaciones" }
                div.stack id="verificaciones" {
                    template { (row(None, sources)) }
                    @for check in &starters { (row(Some(check), sources)) }
                }
                button.btn.small type="button" data-add="#verificaciones" { "Agregar verificación" }
            }
            (ui::radios("priority_rule", "Qué se revisa primero", &options!(Priority), content.map_or(Priority::DEFAULT, |c| c.priority_rule).as_str()))
            (ui::textarea("change_reason", "Qué cambia en esta versión").max(1000).placeholder("Primera versión"))
            (ui::submit("Guardar borrador"))
        },
    )
}

/// The two lists Traza reads, as a starting point.
fn standard() -> Vec<PolicyCheck> {
    LISTS
        .iter()
        .filter_map(|source| {
            Some(PolicyCheck {
                check_id: Identifier::new(format!("source-{source}")).ok()?,
                source_id: Identifier::new(*source).ok()?,
                label: Str::clip(source_name(source)),
                requirement: Requirement::Required,
                collection: Collection::Reader,
                freshness_hours: 24 * 30,
                rationale: Text::clip("Lista oficial de sanciones."),
            })
        })
        .collect()
}

/// Where a check gets its evidence: a list Traza reads, one of other slices or a person.
fn choices(others: &[(String, String)]) -> Vec<Choice> {
    READERS
        .iter()
        .map(|source| Choice::new(*source, source_name(source)))
        .chain(others.iter().map(|(id, name)| Choice::new(id, name)))
        .chain([Choice::new("manual", "Una persona aporta la evidencia")])
        .collect()
}

fn row(check: Option<&PolicyCheck>, others: &[(String, String)]) -> Html {
    let mut sources = choices(others);
    let mut current = String::new();
    if let Some(check) = check {
        current = match check.collection {
            Collection::Manual => "manual".into(),
            Collection::Reader | Collection::PrivateList => check.source_id.to_string(),
        };
        // A list that was retired can no longer be chosen, but the policy still names it.
        if sources.iter().all(|source| source.value != current) {
            sources.push(Choice::new(&current, format!("Lista propia {}", check.label)));
        }
    }
    let days = check.map_or(30, |check| (check.freshness_hours + 23) / 24);
    html! {
        div.stack.tight data-item {
            (ui::text("label[]", "Qué se verifica").value(check.map(|c| c.label.to_string()).unwrap_or_default()).max(200))
            div.cols style="--col:10rem" {
                (ui::select("source[]", "Fuente", sources).value(&current))
                (ui::select("requirement[]", "Exigencia", options!(Requirement)).value(check.map_or(Requirement::Required, |c| c.requirement)))
                (ui::number("days[]", "Días que vale").value(days).between(Some(1), Some(365)))
            }
            (ui::text("rationale[]", "Por qué se pide").value(check.map(|c| c.rationale.to_string()).unwrap_or_default()).max(1000))
            div { button.btn.small.quiet type="button" data-remove { "Quitar verificación" } }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PolicyForm {
    revision: Option<i64>,
    name: Str<3, 200>,
    purpose: Text,
    subject_type: SubjectType,
    jurisdiction: Str<2, 100>,
    priority_rule: Priority,
    change_reason: Text,
    #[serde(default, rename = "label[]")]
    label: Vec<Str<1, 200>>,
    #[serde(default, rename = "source[]")]
    source: Vec<String>,
    #[serde(default, rename = "requirement[]")]
    requirement: Vec<Requirement>,
    #[serde(default, rename = "days[]")]
    days: Vec<i64>,
    #[serde(default, rename = "rationale[]")]
    rationale: Vec<Text>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct PublishForm {
    revision: i64,
    content: Digest,
}
unchecked!(PolicyForm, PublishForm);

impl PolicyForm {
    fn content(self) -> Result<PolicyContent> {
        let count = self.label.len();
        let aligned =
            [self.source.len(), self.requirement.len(), self.days.len(), self.rationale.len()]
                .iter()
                .all(|len| *len == count);
        if !aligned {
            return Err(Error::validation(None, "REQUEST_VALIDATION_FAILED"));
        }
        let identifier = |text: String| {
            Identifier::new(text).map_err(|_| {
                Error::validation(Some("source[]".into()), "REQUEST_VALIDATION_FAILED")
            })
        };
        let mut checks = Vec::with_capacity(count);
        for (index, label) in self.label.iter().enumerate() {
            let source = &self.source[index];
            let (collection, source_id, check_id) = if READERS.contains(&source.as_str()) {
                (Collection::Reader, source.clone(), format!("source-{source}"))
            } else if source.starts_with("plist_") {
                (Collection::PrivateList, source.clone(), format!("private-list-{source}"))
            } else {
                let name: String = slug(label).chars().take(80).collect();
                (Collection::Manual, format!("manual-{name}"), format!("manual-{name}"))
            };
            checks.push(PolicyCheck {
                check_id: identifier(check_id)?,
                source_id: identifier(source_id)?,
                label: label.clone(),
                requirement: self.requirement[index],
                collection,
                freshness_hours: self.days[index].saturating_mul(24),
                rationale: self.rationale[index].clone(),
            });
        }
        let content = PolicyContent {
            name: self.name,
            purpose: self.purpose,
            subject_type: self.subject_type,
            jurisdiction: self.jurisdiction,
            checks: List::new(checks).map_err(crate::full("verificaciones"))?,
            independent_reviewer: true,
            review_role: "reviewer".into(),
            priority_rule: self.priority_rule,
            change_reason: self.change_reason,
        };
        content.check()?;
        Ok(content)
    }
}

async fn create(caller: Caller, Form(key, form): Form<PolicyForm>) -> Out<Response> {
    let content = form.content()?;
    let policy = caller.write(|tx| caller.get::<Cases>().create_policy(tx, &content, &key))?;
    Ok(redirect_with(format!("/policies/{}", policy.policy_id), "Borrador guardado"))
}

async fn save(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<PolicyForm>,
) -> Out<Response> {
    let expected_revision = form
        .revision
        .ok_or_else(|| Error::validation(Some("revision".into()), "FIELD_REQUIRED"))?;
    let body = DraftPolicy { expected_revision, content: form.content()? };
    caller.write(|tx| caller.get::<Cases>().draft_policy(tx, &id, &body, &key))?;
    Ok(redirect_with(format!("/policies/{id}"), "Borrador guardado"))
}

async fn publish(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<PublishForm>,
) -> Out<Response> {
    let body = PublishPolicy { expected_revision: form.revision, content_sha256: form.content };
    let policy = caller.write(|tx| caller.get::<Cases>().publish_policy(tx, &id, &body, &key))?;
    let day = time::date(policy.updated_at.local_date());
    Ok(redirect_with(format!("/policies/{id}"), format!("Política publicada el {day}")))
}
