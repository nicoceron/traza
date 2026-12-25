//! Choosing which parts of a report someone outside may see.

use std::collections::BTreeSet;

use serde::Deserialize;
use serde_json::Value;
use traza_cases::{ui::back, work::Evidence};
use traza_kit::{Digest, Error, List, Result, text::excerpt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html,
    ui::{self, Choice as Part, Tone},
};

use super::{page, paper, said::Said, tab::outcome};
use crate::{
    covered::{self, Choice, Confirmed},
    issued::{self, Field, Source, fields},
    paper::{self as document, html as setter},
};

pub(super) fn routes() -> Routes {
    let path = "/cases/{case}/informes/{report}/cubrir";
    Routes::new().page(path, choose).form(path, create)
}

type Report = (String, String);

const NEVER: &str = "Las entradas de tus listas nunca salen en un informe. Aquí solo se dice con qué lista se comparó y qué resultó.";

/// Parts of the scope as the report tells them. One without the other would make no sense, so
/// those that share a line are chosen together.
const SCOPE: [(&str, &[&str]); 9] = [
    ("Pregunta", &["scope.question"]),
    ("Relación con la empresa", &["scope.relationship"]),
    ("Actividad", &["scope.activity"]),
    ("Si son bienes o servicios", &["scope.offering_kind"]),
    ("Especificación", &["scope.specification"]),
    ("A quién se le vende", &["scope.commercial_context"]),
    ("Dónde", &["scope.geography", "scope.jurisdiction"]),
    ("Fecha de corte", &["scope.as_of"]),
    ("Política", &["scope.policy_name", "scope.policy_version"]),
];

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Shown {
    /// Parts that stay visible, some of them several at once. They are in the address, so the
    /// page can be opened again.
    #[serde(default)]
    parte: Vec<String>,
    /// Set by the form, to tell an empty choice from a first visit.
    #[serde(default)]
    ver: bool,
}
unchecked!(Shown);

async fn choose(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Query(shown): Query<Shown>,
) -> Out<Page> {
    caller.require("report:create")?;
    let (source, names, issuer) = caller.read(|tx| {
        let source = issued::source(tx, &caller, &case, &report, None)?;
        Ok((source, tx.names()?, issued::issuer(tx, tx.principal_id()?)?))
    })?;
    let all = fields::of(&source.input)?;
    let said = Said::new(&names, &all);
    let page = page("Cubrir partes", &case, &source.work.title);
    if shown.parte.is_empty() {
        let first = all.iter().filter(|field| !inside(field)).map(|field| field.field_id.clone());
        return Ok(page
            .lead("Haz una copia del informe para alguien de afuera, sin las partes que no debe ver.")
            .body(html! {
                @if shown.ver { (ui::note(Tone::Bad, "", "Marca al menos una parte para que salga en la copia.")) }
                (parts(&said, &all, &first.collect()))
            }));
    }
    let ids = shown.parte.iter().flat_map(|ids| ids.split_whitespace()).map(str::to_owned);
    let choice = choice(&source, ids.collect())?;
    let kept: BTreeSet<String> = choice.field_ids.iter().cloned().collect();
    let preview = covered::preview(&source, &choice)?;
    let input = covered::draft(&preview, &caller.viewer.principal)?;
    let paper = paper(&caller, &input, &names, &issuer, None)?;
    Ok(page.lead("Así queda la copia. Léela completa antes de crearla.").body(html! {
        (summary(&all, &kept))
        (confirm(&source, &choice, &preview))
        (ui::more("Cambiar las partes que salen", parts(&said, &all, &kept)))
        (setter::article(&paper, false))
        (confirm(&source, &choice, &preview))
    }))
}

/// What stays out, said only to the person making the copy.
fn summary(all: &[Field], kept: &BTreeSet<String>) -> Html {
    let (shown, hidden): (Vec<&Field>, Vec<&Field>) = all
        .iter()
        .filter(|field| !empty(&field.value))
        .partition(|field| kept.contains(&field.field_id));
    if hidden.is_empty() {
        return ui::note(
            Tone::Warn,
            "No cubriste nada",
            "La copia trae todas las partes del informe original.",
        );
    }
    let told: Vec<&Field> =
        hidden.iter().copied().filter(|field| mentioned(field, &shown)).collect();
    html! {
        (ui::note(Tone::Info, "Esto no sale en la copia", html! {
            ul { @for field in &hidden { li { (field.label) } } }
            p { "La copia dice cuántas partes se cubrieron, pero no cuáles. El texto cubierto no queda en los archivos." }
        }))
        @if !told.is_empty() {
            (ui::note(Tone::Warn, "Las verificaciones que salen todavía hablan de esto", html! {
                ul { @for field in &told { li { (field.label) } } }
                p { "Dicen qué resultó y con qué soporte. Si la otra persona no debe saberlo, cubre también las verificaciones." }
            }))
        }
    }
}

/// Whether a check that stays visible rests on this covered piece of evidence.
fn mentioned(field: &Field, shown: &[&Field]) -> bool {
    let Some(id) = field.field_id.strip_prefix("evidence:") else { return false };
    let checks = shown.iter().filter(|field| field.field_id == "checks");
    let checks = checks.filter_map(|field| field.value.as_array()).flatten();
    let cited = checks.filter_map(|check| check.get("evidence_ids")?.as_array()).flatten();
    cited.filter_map(Value::as_str).any(|cited| cited == id)
}

fn confirm(source: &Source, choice: &Choice, preview: &covered::Preview) -> Html {
    let path = super::place(&source.work.case_id, &source.state.report_id, "cubrir");
    ui::form(
        &path,
        html! {
            (ui::hidden("version", choice.parent_version))
            (ui::hidden("input", choice.parent_input_sha256.as_str()))
            (ui::hidden("preview", preview.sha256.as_str()))
            @for id in &choice.field_ids { (ui::hidden("parte", id)) }
            div.row { (ui::submit("Crear copia")) }
        },
    )
}

/// The parts of the report, grouped the way a person thinks about them.
fn parts(said: &Said, all: &[Field], shown: &BTreeSet<String>) -> Html {
    // A part without content has nothing to cover, and must not count as covered.
    let (blank, full): (Vec<&Field>, Vec<&Field>) =
        all.iter().partition(|field| empty(&field.value));
    let scope = SCOPE.iter().filter_map(|(name, ids)| {
        let several = full.iter().filter(|field| ids.contains(&field.field_id.as_str()));
        together(said, name, &several.copied().collect::<Vec<_>>())
    });
    let of = |belongs: fn(&str) -> bool| {
        let some = full.iter().filter(move |field| belongs(&field.field_id));
        some.map(|field| Part::new(&field.field_id, &field.label).hint(hint(said, field)))
    };
    let groups: [(&str, Vec<Part>); 4] = [
        ("Pregunta y alcance", scope.collect()),
        (
            "Respuesta y análisis",
            of(|id| !(id.starts_with("scope.") || id.starts_with("evidence:") || team(id)))
                .collect(),
        ),
        ("Evidencia", of(|id| id.starts_with("evidence:")).collect()),
        ("Trabajo del equipo", of(team).collect()),
    ];
    html! {
        form method="get" {
            div.stack {
                (ui::hidden("ver", true))
                @for field in blank { (ui::hidden("parte", &field.field_id)) }
                p { "Marca lo que la otra persona sí puede ver. Lo demás no queda en la copia, ni oculto ni tachado." }
                @for (name, choices) in groups {
                    @let current: Vec<&str> = choices.iter().map(|part| part.value.as_str())
                        .filter(|ids| ids.split(' ').all(|id| shown.contains(id))).collect();
                    @if !choices.is_empty() { (ui::multi("parte", name, &choices, &current)) }
                }
                div.row { (ui::submit("Ver cómo queda")) }
            }
        }
    }
}

/// Several parts behind one box. Its value holds their identifiers, separated by spaces.
fn together(said: &Said, name: &str, fields: &[&Field]) -> Option<Part> {
    let first = fields.first()?;
    let ids: Vec<&str> = fields.iter().map(|field| field.field_id.as_str()).collect();
    let mut told: Vec<String> = Vec::new();
    for text in fields.iter().map(|field| hint(said, field)) {
        if !told.contains(&text) {
            told.push(text);
        }
    }
    let label = if fields.len() == 1 { &first.label } else { name };
    Some(Part::new(ids.join(" "), label).hint(told.join(". ")))
}

fn hint(said: &Said, field: &Field) -> String {
    if field.value.get("kind").is_some_and(|kind| kind == "private_list") {
        return NEVER.into();
    }
    if field.field_id.starts_with("evidence:") {
        let item: Option<Evidence> = serde_json::from_value(field.value.clone()).ok();
        return item.map_or_else(|| field.context.clone(), |item| document::source(&item));
    }
    let name = field.field_id.strip_prefix("scope.").unwrap_or(&field.field_id);
    let scope = field.field_id.starts_with("scope.");
    if scope || field.value.is_string() {
        excerpt(&said.value(name, &field.value).unwrap_or_default(), 140)
    } else {
        field.context.clone()
    }
}

fn team(id: &str) -> bool {
    ["owner", "note", "tasks"].contains(&id)
}

/// Parts written for the team start covered, and someone has to choose to show them.
fn inside(field: &Field) -> bool {
    team(&field.field_id) && !empty(&field.value)
}

fn empty(value: &Value) -> bool {
    match value {
        Value::Null => true,
        Value::String(text) => text.trim().is_empty(),
        Value::Array(items) => items.is_empty(),
        Value::Object(fields) => fields.values().all(empty),
        _ => false,
    }
}

fn choice(source: &Source, ids: Vec<String>) -> Result<Choice> {
    let ids: BTreeSet<String> = ids.into_iter().collect();
    let ids = List::new(ids.into_iter().collect())
        .map_err(|code| Error::validation(Some("parte".into()), code))?;
    Ok(Choice {
        parent_version: source.state.version,
        parent_input_sha256: Digest::new(source.input_sha256.clone()).map_err(Error::internal)?,
        field_ids: ids,
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Create {
    version: i64,
    input: Digest,
    preview: Digest,
    #[serde(default)]
    parte: List<String, 100>,
}
unchecked!(Create);

async fn create(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Form(key, form): Form<Create>,
) -> Out<Response> {
    let body = Confirmed {
        parent_version: form.version,
        parent_input_sha256: form.input,
        field_ids: form.parte,
        preview_sha256: form.preview,
    };
    traza_kit::Check::check(&body)?;
    let app = &caller.app;
    let receipt = caller.write(|tx| covered::create(tx, app, &case, &report, &body, &key))?;
    let state = issued::run(app, &caller.actor, &receipt.report_id).await?;
    let said = if state.status.done() { "Copia creada" } else { outcome(state.status) };
    Ok(back(&case, &format!("informes/{}", state.report_id), said))
}
