//! Keeping figures in a case. A page shows exactly what will be kept, and the same request that
//! drew it goes to the case, with the digests of the data the person saw.

use serde::{Deserialize, Serialize};
use traza_cases::{
    Cases, WorkFilter,
    ui::back,
    work::{Content, CreateWork, Kind, Revision, Scope},
};
use traza_kit::{
    Check, Error, Identifier, List, Result, Rule, Str, Text, canonical,
    text::{excerpt, together},
    time::today,
};
use traza_web::{
    Caller, Form, Html, Out, Response, Routes, html,
    ui::{self, Choice},
};

use super::{saved, told_apart};
use crate::{
    brief::{ADD, Destination, MAX_BYTES, OPEN, Ready, Terms, department, keep, places, published},
    questions,
};

/// Forms that wait outside the part of the page that changes.
const NEW: &str = "guardar-nuevo";
const EXISTING: &str = "guardar-existente";
/// Briefs one save can hold.
const MAX_ASKED: usize = 6;
/// Cases offered to add the figures to, the latest first.
const CASES: usize = 50;

pub(super) fn routes() -> Routes {
    Routes::new().form("/markets/guardar", save)
}

/// Figures a page shows and can keep.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "tipo", content = "pedido", rename_all = "snake_case")]
pub enum Asked {
    Places(places::Request),
    Figures(published::Request),
    Departments(department::Request),
}

impl Check for Asked {
    fn check(&self) -> Result<(), Rule> {
        match self {
            Self::Places(request) => request.check(),
            Self::Figures(request) => request.check(),
            Self::Departments(request) => request.check(),
        }
    }
}

/// Figures read again, with their drawing.
pub struct Shown {
    pub ready: Ready,
    pub drawing: Html,
    /// Places the figures describe.
    places: Vec<String>,
}

impl Asked {
    fn terms(&self) -> &'static Terms {
        match self {
            Self::Places(_) => &places::TERMS,
            Self::Figures(_) => &published::TERMS,
            Self::Departments(_) => &department::TERMS,
        }
    }

    /// The question of the case becomes the question of its evidence.
    fn about(&mut self, question: &Text) {
        let own = match self {
            Self::Places(request) => &mut request.question,
            Self::Figures(request) => &mut request.question,
            Self::Departments(request) => &mut request.question,
        };
        own.clone_from(question);
    }

    fn read(&self, caller: &Caller) -> Result<Shown> {
        Ok(match self {
            Self::Places(request) => {
                let brief = places::build(caller, request)?;
                Shown {
                    places: saved::places::names(&brief),
                    drawing: saved::places::draw(&brief),
                    ready: brief.ready()?,
                }
            }
            Self::Figures(request) => {
                let brief = published::build(&caller.viewer, request)?;
                let rows = saved::figures::rows(
                    brief.snapshot.cells.iter().map(|cell| cell.row_json.as_str()),
                );
                let rows = rows.unwrap_or_default();
                Shown {
                    places: rows.iter().map(|row| questions::place(&row.geography.label)).collect(),
                    drawing: saved::figures::draw(&rows),
                    ready: brief.ready()?,
                }
            }
            Self::Departments(request) => {
                let brief = department::build(caller, request)?;
                Shown {
                    places: request.selections.iter().map(|side| side.label.to_string()).collect(),
                    drawing: saved::departments::draw(&brief),
                    ready: brief.ready()?,
                }
            }
        })
    }
}

/// Reads everything a page is about to offer and refuses what no case could hold.
pub fn read(caller: &Caller, asked: &[Asked]) -> Result<Vec<Shown>> {
    let shown = asked.iter().map(|asked| asked.read(caller)).collect::<Result<Vec<_>>>()?;
    let size: usize = shown.iter().map(|one| canonical(&one.ready.evidence).len()).sum();
    if size > MAX_BYTES {
        return Err(Error::too_large(
            "KEEP_TOO_LARGE",
            "Son demasiados datos para un solo caso. Elige menos temas, menos lugares o menos años.",
        ));
    }
    Ok(shown)
}

/// Whether the person can keep anything anywhere.
pub fn allowed(caller: &Caller) -> bool {
    caller.can("case:read") && caller.can(ADD)
}

/// What the page shows, for the forms of [`forms`]. It goes inside the part that changes.
pub fn request(asked: &[Asked]) -> Result<Html> {
    let text = serde_json::to_string(asked)?;
    Ok(html! {
        @for id in [NEW, EXISTING] { input type="hidden" form=(id) name="cifras" value=(text); }
    })
}

/// The end of the lead of a page that saves. On a phone the forms are below all the figures.
pub fn way_down() -> Html {
    html! { " " a href="#guardar" { "Ir a los datos del caso" } }
}

/// The latest market cases, to add something to one of them.
pub fn market_cases(caller: &Caller) -> Result<Vec<Choice>> {
    let filter = WorkFilter { kind: Some(Kind::Market), ..WorkFilter::default() };
    let cases = caller.get::<Cases>();
    let open = caller.read(|tx| cases.revisions(tx, &filter, None, CASES))?.items;
    let named = |work: &Revision| {
        let value = format!("{}@{}", work.case_id, work.revision);
        (value, excerpt(&work.title, 70), work.updated_at)
    };
    Ok(told_apart(open.iter().map(named)))
}

/// The two ways of keeping what the page shows. They go outside the part that changes, so
/// changing an option does not erase what the person wrote.
pub fn forms(caller: &Caller, title: &str) -> Result<Html> {
    let open = market_cases(caller)?;
    let key = |id: &str, body: Html| {
        html! {
            form.fields id=(id) method="post" action="/markets/guardar" {
                (ui::hidden("_key", traza_db::Key::random().as_str()))
                (body)
            }
        }
    };
    Ok(html! {
        aside.stack id="guardar" style="position:sticky;top:calc(var(--bar) + 1.5rem);align-self:start" {
            @if caller.can(OPEN) {
                section {
                    h2 { "Abrir un caso" }
                    (key(NEW, html! {
                        (ui::textarea("pregunta", "Qué quieres decidir").max(1000)
                            .placeholder("¿Dónde abrimos primero?"))
                        (ui::text("titulo", "Nombre del caso").value(title).max(200))
                        (ui::submit("Guardar en un caso nuevo"))
                    }))
                }
            }
            @if !open.is_empty() {
                section {
                    h2 { "Usar un caso que ya tienes" }
                    (key(EXISTING, html! {
                        (ui::select("caso", "Caso de mercado", open))
                        p.muted { "Si el caso ya tenía una decisión, vuelve a quedar pendiente para que la revises con estas cifras." }
                        (ui::submit("Agregar a ese caso"))
                    }))
                }
            }
        }
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Keeping {
    /// The request the page was drawn from.
    cifras: Str<2, 900_000>,
    /// `case@revision`, when the figures go to a case that exists.
    caso: Option<Str<3, 200>>,
    pregunta: Option<Text>,
    titulo: Option<Str<1, 200>>,
}

impl Check for Keeping {
    fn check(&self) -> Result<(), Rule> {
        traza_kit::rule!(
            self.caso.is_some() || self.pregunta.is_some(),
            "KEEP_QUESTION",
            "pregunta"
        );
        traza_kit::rule!(self.caso.is_some() || self.titulo.is_some(), "KEEP_TITLE", "titulo");
        Ok(())
    }
}

fn unreadable() -> Error {
    Error::invalid("KEEP_INVALID", "La página ya no es válida. Vuelve a abrirla y elige de nuevo.")
}

async fn save(caller: Caller, Form(key, form): Form<Keeping>) -> Out<Response> {
    let mut asked: Vec<Asked> = serde_json::from_str(&form.cifras).map_err(|_| unreadable())?;
    let known = (1..=MAX_ASKED).contains(&asked.len());
    if !known || asked.iter().any(|one| one.check().is_err()) {
        return Err(unreadable().into());
    }
    let existing = form.caso.as_deref().map(target).transpose()?;
    let permission = if existing.is_some() { ADD } else { OPEN };
    for one in &asked {
        one.terms().check(&caller, permission)?;
    }
    let question = match &existing {
        Some((case, _)) => {
            let cases = caller.get::<Cases>();
            caller.read(|tx| cases.get(tx, case, None))?.content.scope.question
        }
        None => form.pregunta.clone().unwrap_or_default(),
    };
    for one in &mut asked {
        one.about(&question);
    }
    let shown = read(&caller, &asked)?;
    let into = match existing {
        Some((id, revision)) => Destination::Case { id, revision },
        None => {
            let title = form.titulo.clone().unwrap_or_default();
            Destination::New(Box::new(work(&caller, title, question, &shown)?))
        }
    };
    let terms: Vec<&Terms> = asked.iter().map(Asked::terms).collect();
    let evidence = shown.into_iter().map(|one| one.ready.evidence).collect();
    let saved = keep(&caller, &terms, &into, evidence, &key)?;
    let message = match into {
        Destination::New(_) => "Caso abierto con estas cifras",
        Destination::Case { .. } => "Cifras agregadas al caso",
    };
    Ok(back(&saved.case_id, "evidencia", message))
}

/// The case and version that a choice of [`market_cases`] names.
pub fn target(value: &str) -> Result<(String, i64)> {
    let (case, revision) = value.rsplit_once('@').ok_or_else(unreadable)?;
    Ok((case.into(), revision.parse().map_err(|_| unreadable())?))
}

/// A market case about the places of the figures.
fn work(
    caller: &Caller,
    title: Str<1, 200>,
    question: Text,
    shown: &[Shown],
) -> Result<CreateWork> {
    let mut places: Vec<String> = Vec::new();
    for place in shown.iter().flat_map(|one| &one.places) {
        if !places.contains(place) {
            places.push(place.clone());
        }
    }
    let owner = Identifier::new(&caller.viewer.principal).map_err(Error::internal)?;
    let scope = Scope::new(question, Str::clip(together(&places, "y")), today());
    Ok(CreateWork {
        kind: Kind::Market,
        title,
        content: Content::new(owner, scope),
        opportunity_case_id: None,
        candidate_ids: List::default(),
        market_query: Str::default(),
        market_family: Str::default(),
    })
}
