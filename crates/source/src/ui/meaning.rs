//! What the data of each source means, for the person who has to read it and answer for it.

use serde::Deserialize;
use traza_kit::{
    CheckRef, Page as Slice, Str, fmt,
    text::{mentions, together},
    time, unchecked,
};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section, Tone},
};

use super::{People, areas, day, href, meaning_href, standing, state, work};
use crate::{
    catalog,
    contract::{Contract, Field, Receipt},
    meaning::{self, Decide, Facet, Review, Standing, Verdict},
    operations::{self, MeaningDetail, Reviewed},
};

const PAGE: &str = "/meaning-review";
/// Reviews on one page.
const TOLD: usize = 10;
/// What a reviewer answers for, in the order in which the page tells it.
const READ: [Facet; 6] = [
    Facet::Grain,
    Facet::Unit,
    Facet::Universe,
    Facet::TimeBasis,
    Facet::Partition,
    Facet::Crosswalk,
];

pub(super) fn routes() -> Routes {
    Routes::new().page(PAGE, page).form(PAGE, decide)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    /// One description. Without it the page lists them all.
    mapping: Option<CheckRef>,
    estado: Option<Standing>,
    #[serde(default)]
    q: Str<0, 120>,
    /// Continue the history before this review.
    antes: Option<i64>,
}
unchecked!(Asked);

async fn page(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    match &asked.mapping {
        Some(mapping) => one(&caller, mapping, asked.antes),
        None => list(&caller, &asked),
    }
}

fn list(caller: &Caller, asked: &Asked) -> Out<Page> {
    let (mut items, people) = caller.read(|tx| {
        let items = operations::meanings(tx)?.items;
        let reviewers = items.iter().filter_map(|item| item.decision.as_ref());
        let people = People::read(tx, reviewers.map(|review| review.decided_by.as_str()))?;
        Ok((items, people))
    })?;
    let count =
        |wanted: Standing| items.iter().filter(|item| item.decision_state == wanted).count() as i64;
    let waiting = count(Standing::Undecided) + count(Standing::Stale);
    let lead = format!(
        "De {} descripciones, {} y {}.",
        items.len(),
        fmt::count(count(Standing::Approved), "está aprobada", "están aprobadas"),
        fmt::count(waiting, "espera una lectura", "esperan una lectura"),
    );
    let mut chips = vec![(None, format!("Todas {}", items.len()))];
    let shown = |choice: &&Standing| count(**choice) > 0 || asked.estado == Some(**choice);
    chips.extend(
        Standing::ALL.iter().filter(shown).map(|choice| {
            (Some(choice.as_str()), format!("{} {}", choice.label(), count(*choice)))
        }),
    );
    items.retain(|item| {
        let contract = item.contract;
        asked.estado.is_none_or(|wanted| wanted == item.decision_state)
            && mentions(&format!("{} {}", contract.title, contract.publisher), &asked.q)
    });
    // What closes sources or still needs a person goes first, and then what is in use.
    let urgency = |item: &Reviewed| match item.decision_state {
        Standing::Rejected => 0,
        Standing::Stale => 1,
        Standing::Undecided => 2,
        Standing::Approved => 3,
    };
    items.sort_by_key(|item| (urgency(item), item.contract.used_by.is_empty()));
    Ok(Page::new("Significado de los datos", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead(lead)
        .body(html! {
            (areas())
            p { "Cada descripción dice qué significan los campos que Traza lee, en qué unidad están y a quién cubren. Aprobarla deja constancia de que una persona la leyó. Rechazarla cierra las fuentes que la usan." }
            (ui::swap_form(PAGE, "#descripciones", html! {
                @if let Some(chosen) = asked.estado { (ui::hidden("estado", chosen)) }
                div.narrow { (ui::search("q", "Buscar por datos o por entidad").value(&asked.q)) }
            }))
            div id="descripciones" .stack {
                (ui::chips("estado", asked.estado.map(Standing::as_str), &chips))
                @if items.is_empty() {
                    (ui::empty("Ninguna descripción coincide", "Prueba con otra palabra o quita el filtro.", ui::btn(PAGE, "Ver todas")))
                } @else {
                    (ui::table(["Datos", "Fuentes que los usan", "Revisión"]).caption(fmt::count(items.len() as i64, "descripción", "descripciones")).rows(items.iter().map(|item| row(item, &people))))
                }
            }
        }))
}

fn row(item: &Reviewed, people: &People) -> Vec<ui::Cell> {
    let contract = item.contract;
    vec![
        ui::cell(html! {
            a href=(meaning_href(&contract.mapping_id)) { (contract.title) }
            small { (contract.publisher) }
        }),
        ui::cell(html! {
            @if contract.used_by.is_empty() { span.muted { "Ninguna" } }
            @else { (together(&labels(&contract.used_by), "y")) }
        }),
        ui::cell(html! {
            (standing(item.decision_state))
            @if let Some(review) = &item.decision {
                small { (people.of(&review.decided_by)) ", el " (day(review.decided_at)) }
            }
        }),
    ]
}

fn labels(ids: &[String]) -> Vec<&'static str> {
    ids.iter().filter_map(|id| catalog::find(id)).map(|binding| binding.label).collect()
}

fn one(caller: &Caller, mapping: &str, before: Option<i64>) -> Out<Page> {
    let (detail, past, people) = caller.read(|tx| {
        let detail = operations::meaning(tx, mapping)?;
        let past = meaning::history(tx, mapping, before, TOLD)?;
        let reviews = past.items.iter().chain(&detail.reviewed.decision);
        let people = People::read(tx, reviews.map(|review| review.decided_by.as_str()))?;
        Ok((detail, past, people))
    })?;
    let contract = detail.reviewed.contract;
    Ok(Page::new(contract.title.as_str(), Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb(PAGE, "Significado de los datos")
        .lead(format!("Datos de {}. {}.", contract.publisher, contract.reading.status))
        .body(html! {
            div.split {
                div.stack {
                    @if detail.reviewed.decision_state == Standing::Stale {
                        (ui::note(Tone::Review, "Cambió después de revisarse", "La última revisión fue sobre otro texto. Léelo de nuevo antes de contar con él."))
                    }
                    (reading(contract))
                    section {
                        h2 { "Tu decisión" }
                        @if detail.reviewed.decision_state == Standing::Approved {
                            p { "Este texto ya está aprobado. Si encuentras un error, puedes rechazarlo." }
                            (ui::more("Rechazar este significado", form(&detail)))
                        } @else { (form(&detail)) }
                    }
                    @if !past.items.is_empty() {
                        section { h2 { "Historia" } (history(&past, &people, mapping)) }
                    }
                }
                aside.stack { (aside(&detail, &people)) }
            }
        }))
}

/// The whole description, in the order in which it reads best.
fn reading(contract: &Contract) -> Html {
    let text = &contract.reading;
    let grain: Vec<String> = text.grain.iter().cloned().collect();
    html! {
        (aspect(Facet::Grain.label(), &grain))
        section {
            h2 { "Qué significa cada campo" }
            @if text.fields.is_empty() { (unsaid()) }
            @else { (ui::table(["Campo", "Qué significa", "Unidad"]).caption(fmt::count(text.fields.len() as i64, "campo", "campos")).rows(text.fields.iter().map(field))) }
        }
        (aspect(Facet::Universe.label(), &text.universe))
        (aspect(Facet::TimeBasis.label(), &text.time_basis))
        (aspect(Facet::Partition.label(), &text.partition))
        (aspect(Facet::Crosswalk.label(), &text.crosswalk))
        @if !text.warnings.is_empty() { (aspect("Con qué hay que tener cuidado", &text.warnings)) }
        section {
            h2 { "En qué se apoya" }
            @if text.evidence.is_empty() { (unsaid()) }
            @else { ul { @for receipt in &text.evidence { li { (proof(receipt)) } } } }
        }
    }
}

fn aspect(title: &str, lines: &[String]) -> Html {
    html! {
        section {
            h2 { (title) }
            @match lines {
                [] => (unsaid()),
                [only] => p { (only) },
                many => ul { @for line in many { li { (line) } } },
            }
        }
    }
}

/// Silence is something a reviewer has to see.
fn unsaid() -> Html {
    html! { p.muted { "La descripción no dice nada de esto." } }
}

fn field(field: &Field) -> Vec<ui::Cell> {
    vec![
        ui::cell(html! { code { (field.field) } }),
        ui::cell(&field.meaning),
        ui::cell(html! {
            @if let Some(unit) = &field.unit { (unit) } @else { span.muted { "No la dice" } }
        }),
    ]
}

fn proof(receipt: &Receipt) -> Html {
    let host = receipt.url.as_deref().and_then(|url| url::Url::parse(url).ok());
    let host = host.as_ref().and_then(|url| url.host_str()).unwrap_or_default().to_owned();
    html! {
        @match &receipt.url {
            Some(url) => { a href=(url) target="_blank" rel="noopener noreferrer" { (receipt.label) " en " (host) } }
            None => (receipt.label),
        }
        @if let Some(sha256) = &receipt.sha256 { " " (ui::more("Huella del archivo", html! { code { (sha256) } })) }
    }
}

fn aside(detail: &MeaningDetail, people: &People) -> Html {
    let item = &detail.reviewed;
    let contract = item.contract;
    let record = serde_json::to_string_pretty(detail.raw_contract).unwrap_or_default();
    html! {
        section {
            h2 { "Revisión" }
            p { (standing(item.decision_state)) }
            @if let Some(review) = &item.decision {
                p { (people.of(&review.decided_by)) ", el " (time::moment(review.decided_at)) }
            }
        }
        section {
            h2 { "Fuentes que los usan" }
            @if contract.used_by.is_empty() { p { "Ninguna fuente usa estos datos hoy." } }
            @else {
                ul {
                    @for serving in &detail.impact.serving {
                        @if let Some(binding) = catalog::find(&serving.capability_id) {
                            li {
                                div { a href=(href(&binding.capability_id)) { (binding.label) } }
                                (state(serving))
                            }
                        }
                    }
                }
            }
        }
        section {
            h2 { "Texto exacto" }
            p { "La decisión vale para este registro. Si cambia una sola palabra, hay que leerlo de nuevo." }
            (ui::more("Ver el registro completo", html! {
                pre tabindex="0" role="region" aria-label="Registro completo" { (record) }
            }))
        }
    }
}

fn form(detail: &MeaningDetail) -> Html {
    let item = &detail.reviewed;
    let contract = item.contract;
    let review = item.decision.as_ref();
    let closed = detail.impact.reject_blocks.len() as i64;
    let rejected = review.is_some_and(|review| review.decision == Verdict::Reject);
    let reject = match closed {
        0 => "Rechazar este significado".to_owned(),
        n => format!("Rechazar y cerrar {}", fmt::count(n, "fuente", "fuentes")),
    };
    let approve = if rejected && closed > 0 {
        "Aprobar y dejar de cerrar sus fuentes"
    } else {
        "Aprobar este significado"
    };
    ui::form(
        PAGE,
        html! {
            (ui::hidden("mapping_id", &contract.mapping_id))
            (ui::hidden("contract_sha256", &contract.contract_sha256))
            @if let Some(review) = review { (ui::hidden("expected_revision", review.revision)) }
            (ui::multi("evidence_checked", "Marca lo que revisaste", &READ.map(|facet| Choice::new(facet.as_str(), facet.label())), &[]))
            (ui::textarea("rationale", "Por qué").max(2000).hint("Al menos diez caracteres. Queda en la historia con tu nombre."))
            (consequences(detail))
            div.row {
                @if item.decision_state != Standing::Approved {
                    button.btn.main type="submit" name="decision" value=(Verdict::Approve) { (approve) }
                }
                @if item.decision_state != Standing::Rejected {
                    button.btn.danger type="submit" name="decision" value=(Verdict::Reject) { (reject) }
                }
            }
        },
    )
}

/// What each decision does, before anybody takes it.
fn consequences(detail: &MeaningDetail) -> Html {
    let sources = labels(&detail.impact.reject_blocks);
    let now = detail.reviewed.decision_state;
    html! {
        ul {
            @if now != Standing::Approved {
                li { "Si lo apruebas, queda constancia de que leíste este texto. No dice que la fuente esté completa ni al día." }
            }
            @if now != Standing::Rejected {
                @if sources.is_empty() { li { "Si lo rechazas, ninguna fuente se cierra, porque ninguna usa estos datos." } }
                @else {
                    li {
                        @match sources.as_slice() {
                            [only] => { "Si lo rechazas, la fuente «" (only) "» se cierra para todos desde la próxima consulta." }
                            many => { "Si lo rechazas, estas fuentes se cierran para todos desde la próxima consulta. " (together(many, "y")) "." }
                        }
                    }
                    li { (work::count(&detail.impact.work, sources.len())) }
                }
            }
        }
    }
}

fn history(past: &Slice<Review>, people: &People, mapping: &str) -> Html {
    let entries: Vec<_> = past
        .items
        .iter()
        .map(|review| {
            let verb = match review.decision {
                Verdict::Approve => "lo aprobó",
                Verdict::Reject => "lo rechazó",
            };
            let checked: Vec<String> =
                review.evidence_checked.iter().map(|facet| facet.label().to_lowercase()).collect();
            (
                review.decided_at,
                html! { (people.of(&review.decided_by)) " " (verb) },
                Some(html! {
                    div { (review.rationale) }
                    div { "Revisó " (together(&checked, "y")) "." }
                }),
            )
        })
        .collect();
    html! {
        (ui::history(&entries))
        @if let Some(older) = &past.next_cursor {
            div.row { (ui::small_btn(&format!("{}&antes={older}", meaning_href(mapping)), "Ver revisiones anteriores")) }
        }
    }
}

async fn decide(caller: Caller, Form(key, body): Form<Decide>) -> Out<Response> {
    let review = caller.write(|tx| {
        let contract = operations::description(&body.mapping_id)?;
        meaning::decide(tx, &body, contract, &key)
    })?;
    let message = match review.decision {
        Verdict::Approve => "Este significado quedó aprobado",
        Verdict::Reject if review.affected_capabilities.is_empty() => {
            "Este significado quedó rechazado"
        }
        Verdict::Reject => "Este significado quedó rechazado y sus fuentes están cerradas",
    };
    Ok(redirect_with(meaning_href(&review.mapping_id), message))
}
