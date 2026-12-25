//! Keeps a reading in a case. The person sees exactly what will be kept, and if a figure changed
//! by the time they confirm, nothing is saved.

use std::collections::BTreeMap;

use serde::Deserialize;
use traza_cases::{
    ui::href,
    work::{Content, Scope},
};
use traza_kit::{
    Check as _, Digest, Error, Identifier, List, Result, Str, Text, canonical, sha256, unchecked,
};
use traza_web::{
    Caller, Form, Out, Page, Response, Routes,
    axum::extract::RawQuery,
    html, redirect_with,
    ui::{self, Section, Tone},
};

use super::{
    brief::lettered,
    figures,
    pick::Offers,
    reading,
    scene::Scene,
    sources,
    view::{Asked, Tab, View},
};
use crate::{
    briefs::{self, Chosen, Request, Save, Spot, exact},
    layers::{Layer, Reading, Theme},
    selection::{Circle, Selection},
    service::known,
};

const HERE: &str = "/geo/guardar";

pub fn routes() -> Routes {
    Routes::new().page(HERE, ask).form(HERE, save)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Keep {
    /// The view, as its address says it.
    vista: String,
    /// Digest of what the person was looking at.
    visto: String,
    titulo: Str<1, 200>,
    pregunta: Text,
    lugar_a: Str<1, 120>,
    lugar_b: Option<Str<1, 120>>,
}
unchecked!(Keep);

async fn read(caller: &Caller, query: &str) -> Result<Scene> {
    caller.require("case:create")?;
    caller.require("geography:read")?;
    let asked = Asked::read(Some(query));
    let layer = known(asked.one("layer").unwrap_or_default())?;
    let view = View { search: String::new(), ..View::read(&asked, layer) };
    Scene::read(caller, &Offers::read(caller)?, view).await
}

/// Readings that will be kept, the first place first.
fn kept(scene: &Scene) -> impl Iterator<Item = (Option<Circle>, &Selection)> {
    let first = scene.first.as_ref().map(|(found, _)| (scene.view.first(), &**found));
    first.into_iter().chain([(scene.view.circle(), &*scene.found)])
}

fn seen(scene: &Scene) -> String {
    sha256(kept(scene).map(|(_, found)| sha256(canonical(found))).collect::<String>())
}

/// An example of what people ask about each kind of layer.
fn question(layer: &Layer) -> &'static str {
    match (layer.reading, layer.theme) {
        (Reading::CensusBlocks | Reading::PopulationZones, _) => {
            "¿Hay suficientes personas cerca para abrir aquí?"
        }
        (Reading::Buildings, _) => "¿Qué tan construida está esta esquina?",
        (Reading::Events, _) => "¿Qué tan seguro es llegar a este punto?",
        (Reading::Sites, _) => "¿Qué colegios y hospitales quedan cerca?",
        (_, Theme::Hazard) => "¿Qué le podría pasar a este terreno?",
        _ => "¿Qué tipo de zona es esta y cuánto vale el suelo?",
    }
}

/// How the case will call each place, until the person writes something better.
fn names(scene: &Scene) -> [String; 2] {
    let [first, second] = reading::places(scene);
    match &scene.first {
        None => [reading::title(scene), second],
        // Two places need two names.
        Some(_) if first == second => ["A", "B"].map(|letter| lettered(letter, &first)),
        Some(_) => [first, second],
    }
}

async fn ask(caller: Caller, RawQuery(query): RawQuery) -> Out<Page> {
    let scene = read(&caller, query.as_deref().unwrap_or_default()).await?;
    let view = &scene.view;
    let layer = view.layer;
    let map = view.shown_as(Tab::Map).address();
    let comparison = match &scene.first {
        Some((first, _)) => Some(briefs::rows(first, &scene.found)?),
        None => None,
    };
    let places = names(&scene);
    let [first, second] = &places;
    let about = match comparison {
        Some(_) => format!("dos lugares de {}", layer.city.name),
        None => first.clone(),
    };
    let what = if comparison.is_some() { "Comparación" } else { "Lectura" };
    Ok(Page::new(format!("Guardar esta {}", what.to_lowercase()), Section::Map)
        .crumb(&map, "Mapa")
        .lead("Se abre un caso con estas cifras, su fuente y su fecha. Si la capa cambia después, el caso conserva lo que ves aquí.")
        .style("geo.css")
        .origin(sources::origin(&scene.edition.manifest))
        .body(html! {
            section {
                h2 { (layer.name) }
                p.big { (reading::finding(&scene)) }
                @if comparison.is_some() { p { (reading::positions(&scene)) } }
                p.muted { (reading::kept(layer, &scene.found).join(" ")) }
                @match &comparison {
                    Some(rows) => (figures::comparison(Some(layer), None, rows, false)),
                    None => (figures::totals(Some(layer), &scene.found)),
                }
            }
            @if scene.is_sample() {
                (ui::note(Tone::Warn, "Son datos de muestra", "Sirven para probar cómo se guarda. No los uses para decidir."))
            }
            (ui::form(HERE, html! {
                (ui::hidden("vista", view.query()))
                (ui::hidden("visto", seen(&scene)))
                (ui::text("titulo", "Título del caso").value(format!("{} en {about}", layer.name)).max(200))
                (ui::textarea("pregunta", "Qué quieres responder").placeholder(question(layer)).max(1000))
                @if scene.first.is_some() {
                    (ui::text("lugar_a", "Nombre del lugar A").value(first).max(120))
                    (ui::text("lugar_b", "Nombre del lugar B").value(second).max(120))
                } @else {
                    (ui::text("lugar_a", "Nombre del lugar").value(first).max(120))
                }
                div.row {
                    button.btn.main type="submit" { "Guardar en un caso" }
                    (ui::link_btn(&map, "Volver al mapa"))
                }
            }))
        }))
}

async fn save(caller: Caller, Form(key, keep): Form<Keep>) -> Out<Response> {
    let scene = read(&caller, &keep.vista).await?;
    if seen(&scene) != keep.visto {
        return Err(Error::conflict(
            "GEO_BRIEF_PREVIEW_CHANGED",
            "Los datos cambiaron desde que los revisaste. Vuelve al mapa y míralos de nuevo antes \
             de guardar.",
        )
        .into());
    }
    let labels = std::iter::once(keep.lugar_a).chain(keep.lugar_b);
    let chosen = kept(&scene).zip(labels);
    let chosen = chosen.map(|((circle, found), label)| choose(&scene, circle, found, label));
    let request = Request {
        kind: briefs::About::City,
        title: keep.titulo,
        question: keep.pregunta,
        selections: List::new(chosen.collect::<Result<_>>()?).map_err(Error::internal)?,
    };
    request.check()?;
    let preview = briefs::preview(&caller, &request).await?;
    let owner = Identifier::new(&caller.viewer.principal).map_err(Error::internal)?;
    let sample = if scene.is_sample() { ", datos de muestra" } else { "" };
    let scope = Scope::new(
        request.question.clone(),
        Str::clip(format!("{}{sample}", scene.view.layer.city.name)),
        scene.edition.manifest.acquisition.retrieved_to.local_date(),
    );
    let digest = Digest::new(&preview.sha256).map_err(Error::internal)?;
    let command = Save::new(Content::new(owner, scope), request, digest);
    command.check()?;
    let work = briefs::save(&caller, &key, &command).await?;
    Ok(redirect_with(href(&work.case_id, ""), "La lectura quedó guardada en este caso"))
}

/// The exact reading behind one place.
fn choose(
    scene: &Scene,
    circle: Option<Circle>,
    found: &Selection,
    label: Str<1, 120>,
) -> Result<Chosen> {
    let digits = |value: f64| {
        exact(&value.to_string()).ok_or_else(|| Error::internal("a coordinate is not a number"))
    };
    let circle = match circle {
        Some(circle) => Some(Spot {
            lon: digits(circle.lon)?,
            lat: digits(circle.lat)?,
            radius_m: digits(circle.radius_m)?,
        }),
        None => None,
    };
    let mut filters = BTreeMap::new();
    for (name, values) in &found.filters {
        let values = values.iter().map(Str::new).collect::<std::result::Result<Vec<_>, _>>();
        let values = List::new(values.map_err(Error::internal)?).map_err(Error::internal)?;
        filters.insert(name.clone(), values);
    }
    Ok(Chosen {
        label,
        layer_id: found.layer_id.clone(),
        revision_id: scene.edition.revision().into(),
        circle,
        filters,
        related_revisions: found.related_revisions.clone(),
    })
}
