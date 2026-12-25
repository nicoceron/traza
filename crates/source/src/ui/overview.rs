//! Which sources can be trusted today, and what needs a person.

use traza_db::Tx;
use traza_kit::{Result, fmt, text::together, time};
use traza_net::Lake;
use traza_web::{
    Caller, Html, Out, Page, Routes, html,
    ui::{self, Item, Mark, Section},
};

use super::{areas, href, state};
use crate::{
    adoption,
    capability::{Serving, State},
    catalog, contract,
    decision::{self, Action, Aspect, Decision, Verdict},
    meaning::{self, Review, Standing},
    operations::{self, Overview},
    runtime::Runtime,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/source-operations", page)
}

/// What happens to a source whose stored copies cannot be read.
pub(super) const UNREADABLE: &str = "Traza no puede abrir una de las copias que guarda de esta fuente. Hay que descargarla de nuevo.";

/// Something that waits for whoever runs the sources.
struct Pending {
    href: String,
    title: String,
    body: String,
    state: Html,
    since: Option<String>,
}

async fn page(caller: Caller) -> Out<Page> {
    let lake = caller.get::<Lake>();
    let (sources, pending) = caller.read(|tx| {
        let sources = operations::all(tx, lake)?.items;
        let pending = pending(tx, lake, &sources)?;
        Ok((sources, pending))
    })?;
    let layer = |source: &&Overview| catalog::layer_of(&source.binding.capability_id).is_some();
    // A closed source stays in sight even when this installation has nothing from it.
    let here = |source: &&Overview| ready(source) || source.serving.state != State::Active;
    let national: Vec<&Overview> = sources.iter().filter(|source| !layer(source)).collect();
    let layers: Vec<&Overview> = sources.iter().filter(layer).filter(here).collect();
    let absent: Vec<&Overview> =
        sources.iter().filter(layer).filter(|source| !here(source)).collect();
    Ok(Page::new("Estado de las fuentes", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(summary(&sources))
        .body(html! {
            (areas())
            section {
                h2 { "Necesita atención" }
                @if pending.is_empty() {
                    p { "Ninguna fuente está cerrada y ninguna copia guardada perdió columnas que Traza necesite. Traza lo comprueba cada diez minutos." }
                } @else {
                    (ui::items(pending.into_iter().map(|item| {
                        let mut entry = Item::new(item.href, item.title).body(item.body).meta(item.state);
                        if let Some(since) = item.since { entry = entry.meta(since); }
                        entry
                    })))
                }
            }
            section { h2 { "Fuentes nacionales" } (table(&national, "fuente", "fuentes")) }
            section {
                h2 { "Capas de las ciudades" }
                @if layers.is_empty() { p { "Esta instalación todavía no guarda ninguna capa." } }
                @else { (table(&layers, "capa", "capas")) }
                @if !absent.is_empty() {
                    (ui::more(&fmt::count(absent.len() as i64, "capa que esta instalación no guarda", "capas que esta instalación no guarda"), html! {
                        ul { @for source in &absent { li { a href=(href(&source.binding.capability_id)) { (source.binding.label) } } } }
                    }))
                }
            }
        }))
}

fn ready(source: &Overview) -> bool {
    source.runtime.as_ref().is_some_and(|runtime| runtime.configured)
}

/// `De 23 fuentes, 8 responden hoy y 15 no tienen datos en esta instalación.`
fn summary(sources: &[Overview]) -> String {
    let count = |test: &dyn Fn(&Overview) -> bool| {
        sources.iter().filter(|source| test(source)).count() as i64
    };
    let open = |source: &Overview| source.serving.state == State::Active;
    let answering = count(&|source| open(source) && ready(source));
    let closed = count(&|source| !open(source));
    let damaged = count(&|source| open(source) && source.runtime.is_none());
    let empty = count(&|source| open(source) && !ready(source)) - damaged;
    let mut parts = vec![fmt::count(answering, "responde hoy", "responden hoy")];
    if closed > 0 {
        parts.push(fmt::count(closed, "está cerrada", "están cerradas"));
    }
    if damaged > 0 {
        parts.push(fmt::count(damaged, "tiene una copia dañada", "tienen una copia dañada"));
    }
    if empty > 0 {
        let many = "no tienen datos en esta instalación";
        parts.push(fmt::count(empty, "no tiene datos en esta instalación", many));
    }
    format!("De {} fuentes, {}.", sources.len(), together(&parts, "y"))
}

fn pending(tx: &Tx, lake: &Lake, sources: &[Overview]) -> Result<Vec<Pending>> {
    let mut pending = Vec::new();
    for source in sources {
        let id = &source.binding.capability_id;
        if source.serving.state != State::Active {
            pending.push(Pending {
                href: href(id),
                title: source.binding.label.into(),
                body: cause(tx, &source.serving)?,
                state: state(&source.serving),
                since: source.serving.since.map(|at| format!("Desde el {}", time::moment(at))),
            });
        } else if source.runtime.is_none() {
            pending.push(Pending {
                href: href(id),
                title: source.binding.label.into(),
                body: UNREADABLE.into(),
                state: ui::mark(Mark::Due, "Abierta, con un problema"),
                since: None,
            });
        } else if let Some(gate) = source
            .gates()
            .into_iter()
            .find(|gate| gate.state == Verdict::Failed || gate.code == "PUBLISHED_SCHEMA_CHANGED")
        {
            pending.push(Pending {
                href: href(id),
                title: source.binding.label.into(),
                body: gate.detail,
                state: ui::mark(Mark::Due, "Abierta, con un problema"),
                since: None,
            });
        }
    }
    pending.extend(waiting_version(tx, lake)?);
    pending.extend(waiting_meanings(tx)?);
    Ok(pending)
}

/// Why a source is closed, in the words of whoever closed it.
pub(super) fn cause(tx: &Tx, serving: &Serving) -> Result<String> {
    if serving.state == State::Blocked {
        let reviews = meaning::current(tx)?;
        let mut told = Vec::new();
        for review in meaning::blocking(&reviews, &serving.capability_id) {
            told.push(format!(
                "{} {}. {}",
                tx.name_of(&review.decided_by)?,
                reviewed(review),
                review.rationale
            ));
        }
        return Ok(told.join(" "));
    }
    let decided = decision::latest(tx, &serving.capability_id, None)?;
    Ok(match decided.filter(|decision| decision.state != State::Active) {
        Some(decision) => {
            let name = tx.name_of(&decision.decided_by)?;
            format!("{}. {}", action(&decision, &name), decision.reason)
        }
        None => serving.customer_message.clone().unwrap_or_default(),
    })
}

/// `Marta Ríos la puso en pausa`
pub(super) fn action(decision: &Decision, name: &str) -> String {
    let verb = match decision.action {
        Action::Quarantine => "la puso en pausa",
        Action::Withdraw => "la retiró",
        Action::Restore => "la volvió a abrir",
    };
    format!("{name} {verb}")
}

/// `rechazó el significado de «Directorio de empresas»`
pub(super) fn reviewed(review: &Review) -> String {
    let verb = match review.decision {
        meaning::Verdict::Approve => "aprobó",
        meaning::Verdict::Reject => "rechazó",
    };
    let title = contract::find(&review.mapping_id)
        .map_or(review.mapping_id.as_str(), |contract| contract.title.as_str());
    format!("{verb} el significado de «{title}»")
}

/// A download of the directory that nobody has compared with the one in use.
fn waiting_version(tx: &Tx, lake: &Lake) -> Result<Option<Pending>> {
    Ok(adoption::waiting(tx, lake)?.map(|newest| Pending {
        href: "/source-operations/versiones".into(),
        title: "Hay una descarga nueva del directorio de empresas".into(),
        body: "Nadie la lee todavía. Compárala con la que está en uso y decide si la cambias."
            .into(),
        state: ui::mark(Mark::Due, "Esperando revisión"),
        since: Some(format!("Descargada el {}", time::moment(newest.downloaded_at()))),
    }))
}

/// One entry for everything that a person has not read yet.
fn waiting_meanings(tx: &Tx) -> Result<Option<Pending>> {
    if !tx.can("semantics:review") {
        return Ok(None);
    }
    let all = operations::meanings(tx)?.items;
    let waiting = |item: &&operations::Reviewed| {
        matches!(item.decision_state, Standing::Undecided | Standing::Stale)
    };
    let count = all.iter().filter(waiting).count();
    if count == 0 {
        return Ok(None);
    }
    let many = "descripciones de datos esperan una lectura";
    Ok(Some(Pending {
        href: "/meaning-review".into(),
        title: fmt::count(count as i64, "descripción de datos espera una lectura", many),
        body: "Dicen qué significa cada campo, en qué unidad está y a quién cubre. Las fuentes \
               responden mientras tanto."
            .into(),
        state: ui::mark(Mark::Open, "Sin revisar"),
        since: None,
    }))
}

fn table(sources: &[&Overview], one: &str, many: &str) -> Html {
    let rows = sources.iter().map(|source| {
        let binding = source.binding;
        let status = match (source.serving.state, &source.runtime) {
            (State::Active, None) => ui::mark(Mark::Due, "Copia dañada"),
            (State::Active, Some(now)) if !now.configured => ui::mark(Mark::Open, "Sin datos aquí"),
            _ => state(&source.serving),
        };
        vec![
            ui::cell(html! {
                a href=(href(&binding.capability_id)) { (binding.label) }
                small { (binding.description) }
            }),
            ui::cell(status),
            source.runtime.as_ref().map(dated).unwrap_or_default().into(),
            ui::cell(to_review(source)),
        ]
    });
    let caption = fmt::count(sources.len() as i64, one, many);
    html! { (ui::table(["Fuente", "Estado", "Datos", "Por revisar"]).caption(caption).rows(rows)) }
}

/// How old what people read is, in a few words.
pub(super) fn dated(runtime: &Runtime) -> String {
    let code = runtime.gates.iter().find(|gate| gate.gate == Aspect::Freshness);
    let code = code.map(|gate| gate.code.as_str()).unwrap_or_default();
    let day = |run: Option<&crate::runtime::Run>| {
        run.map(|run| time::date(run.started_at.local_date())).unwrap_or_default()
    };
    match code {
        "NOT_CONFIGURED" => "Ninguno".into(),
        "SAMPLE_DATA" => "Inventados, de ejemplo".into(),
        "LIVE_READ" => "Se consultan en vivo".into(),
        "RETAINED_EDITION" if runtime.runs.is_empty() => "Vienen dentro de Traza".into(),
        "NO_ACCEPTED_RUN" => "Se consultan cada vez".into(),
        "LAST_RUN_COMPLETED" => format!("Última verificación, {}", day(runtime.runs.first())),
        // The oldest copy says how far behind the answer may be.
        _ => format!("Copia del {}", day(runtime.runs.last())),
    }
}

fn to_review(source: &Overview) -> Html {
    let short = |code: &str| {
        Some(match code {
            "NO_STEWARD_DECISION" => "Aprobar su significado",
            "MEANING_CHANGED_SINCE_REVIEW" => "Su significado cambió",
            "MEANING_REJECTED" | "CONTRACT_BLOCKED" => "Su significado tiene problemas",
            "NO_REVIEWED_CONTRACT" => "Nadie describió sus datos",
            "STORED_SCHEMA_CHANGED" | "PUBLISHED_SCHEMA_CHANGED" => "Cambió de formato",
            "OLDER_THAN_RETENTION" => "Copia vieja",
            "SOURCE_INDEX_UNAVAILABLE" => "Descargar su copia de nuevo",
            _ => return None,
        })
    };
    let notes: Vec<&str> = source.gates().iter().filter_map(|gate| short(&gate.code)).collect();
    html! {
        @if notes.is_empty() { span.muted { "Nada pendiente" } }
        @for note in notes { div { (note) } }
    }
}
