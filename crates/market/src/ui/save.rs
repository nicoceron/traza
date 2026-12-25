//! Keeps the records a person chose as an opportunity, which is a case.

use chrono::Datelike;
use serde::Deserialize;
use traza_cases::{
    buyer::{BuyerScope, Observation, Phase, SaveOpportunity},
    opportunity,
    work::Offering,
};
use traza_db::Key;
use traza_kit::{Check, Error, List, Result, Str, digest, time, unchecked};
use traza_net::Evidence;
use traza_web::{
    App, Caller, Form, Html, Out, Query, Response, Routes, ToHtml, html, options, redirect_with,
    ui::{self, Choice},
    viewer,
};

use super::{
    address::{Address, Stage, place, since, topic},
    parts::explained,
};
use crate::{
    buyers::{
        announced::{self, Announced},
        records::{self, Sealing},
        save_snapshot,
        search::{Search, history},
    },
    portal,
};

/// Form that the checkboxes of a table belong to, wherever they are on the page.
pub const FORM: &str = "guardar";
/// Records that one saved search keeps.
const KEPT: usize = 50;

pub(super) fn routes() -> Routes {
    Routes::new().form("/customers/guardar", save)
}

/// Whether the person behind this request can keep what they choose. The others only read.
pub fn allowed() -> bool {
    viewer().is_some_and(|viewer| viewer.can("case:create"))
}

/// The checkbox that adds a record to what will be saved.
pub fn pick(record: &str, label: impl ToHtml, on: bool) -> Html {
    html! {
        @if allowed() {
            label.option {
                input type="checkbox" name="registro" value=(record) form=(FORM) checked[on];
                span { (label) }
            }
        } @else { (label) }
    }
}

/// Fields that turn the chosen records into an opportunity.
pub fn form(address: &Address, stage: Stage, buyer: Option<&str>, title: &str) -> Html {
    if !allowed() {
        return html! {};
    }
    let action = address.link("/customers/guardar", &[("etapa", stage.as_str())]);
    let kinds: Vec<Choice> = options!(Offering);
    html! {
        section {
            h2 { "Guardar como oportunidad" }
            p.muted { "Traza guarda los registros marcados tal como están hoy y abre un caso para decidir si te presentas." }
            form.fields id=(FORM) method="post" action=(action) {
                input type="hidden" name="_key" value=(Key::random().as_str());
                @if let Some(buyer) = buyer { (ui::hidden("entidad", buyer)) }
                (ui::text("titulo", "Nombre de la oportunidad").value(title).max(300))
                (ui::radios("ofrece", "Qué ofreces", &kinds, Offering::Goods.as_str()))
                (ui::textarea("nota", "Nota").max(5000).optional()
                    .placeholder("Lo que sabes de esta entidad o de lo que pide"))
                (ui::submit("Guardar oportunidad"))
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    entidad: Option<Str<1, 300>>,
    #[serde(default)]
    registro: Vec<Str<1, 100>>,
    titulo: Str<3, 300>,
    ofrece: Offering,
    #[serde(default)]
    nota: Str<0, 5000>,
}
unchecked!(Chosen);

async fn save(
    caller: Caller,
    Query(address): Query<Address>,
    Form(key, form): Form<Chosen>,
) -> Out<Response> {
    caller.require("entity:read")?;
    caller.require("case:create")?;
    // The boxes are in the table, far from the button, so these errors go above the form.
    let chosen: Vec<String> = form.registro.iter().map(ToString::to_string).collect();
    if chosen.is_empty() {
        return Err(Error::validation(None, "BUYER_SELECTION_REQUIRED").into());
    }
    let too_many = |_| Error::validation(None, "BUYER_SELECTION_TOO_LARGE");
    let observation_ids = List::new(chosen.clone()).map_err(too_many)?;
    let search = address.search()?;
    let read = read(&caller.app, &search, address.stage(), form.entidad.as_deref());
    let read = read.await.map_err(explained)?;
    let (rows, cut) = shorten(read.rows, &chosen);
    if !chosen.iter().all(|id| rows.iter().any(|row| row.observation_id == *id)) {
        return Err(Error::conflict(
            "BUYER_SELECTION_GONE",
            "La fuente ya no publica alguno de esos registros. Vuelve a abrir la búsqueda y elige de nuevo.",
        )
        .into());
    }
    let publication = portal::publication(&caller.app, read.phase.dataset(), 3600).await?;
    let sealing = Sealing {
        query_sha256: read.evidence.sha256.clone(),
        observed_at: read.evidence.fetched_at,
        truncated: cut || !read.evidence.complete,
        unsafe_links: false,
        extra: conditions(&search, form.entidad.as_ref().and(rows.first())),
    };
    let snapshot = sealing.close(scope(&search, read.phase, &rows), &publication, rows)?;
    let body = SaveOpportunity {
        snapshot_id: snapshot.snapshot_id.clone(),
        observation_ids,
        title: form.titulo,
        offering_kind: form.ofrece,
        commercial_context: None,
        specification: Str::default(),
        note: form.nota,
    };
    body.check()?;
    let request = digest(&body);
    let saved = caller.write(|tx| match opportunity::operation(tx, &key, &request) {
        Err(error) if error.is("OPPORTUNITY_OPERATION_NOT_FOUND") => {
            save_snapshot(tx, &snapshot, publication.sample)?;
            opportunity::save(tx, &body, &snapshot, &key)
        }
        done => done,
    })?;
    let case = traza_cases::ui::href(&saved.case_id, "opportunity");
    Ok(redirect_with(&case, "Oportunidad guardada"))
}

/// The records of one search, as the page showed them.
struct Read {
    phase: Phase,
    rows: Vec<Observation>,
    evidence: Evidence,
}

async fn read(app: &App, search: &Search, stage: Stage, buyer: Option<&str>) -> Result<Read> {
    let announced = |phase, found: Announced| {
        let mine = |item: &announced::Announcement| buyer.is_none_or(|buyer| item.buyer == buyer);
        let rows = found.items.into_iter().filter(mine).map(|item| item.record).collect();
        Read { phase, rows, evidence: found.evidence }
    };
    match stage {
        Stage::Processes => {
            Ok(announced(Phase::Processes, announced::processes(app, search).await?))
        }
        Stage::Plans => Ok(announced(Phase::Plans, announced::plans(app, search).await?)),
        Stage::Buyers => {
            let needed = || Error::validation(Some("entidad".into()), "FIELD_REQUIRED");
            let found = history(app, search, buyer.ok_or_else(needed)?).await?;
            let phase = Phase::Contracts;
            let fields = records::fields(phase);
            let rows = found.contracts.iter().map(|item| fields.observe(phase, &item.row));
            Ok(Read { phase, rows: rows.collect::<Result<_>>()?, evidence: found.evidence })
        }
    }
}

/// Keeps the chosen records and the first of the others. The second value tells whether some
/// were left out.
fn shorten(rows: Vec<Observation>, chosen: &[String]) -> (Vec<Observation>, bool) {
    let total = rows.len();
    let mut spare = KEPT.saturating_sub(chosen.len());
    let kept: Vec<Observation> = rows
        .into_iter()
        .filter(|row| {
            let wanted = chosen.contains(&row.observation_id);
            let fits = wanted || spare > 0;
            if !wanted {
                spare = spare.saturating_sub(1);
            }
            fits
        })
        .collect();
    let cut = kept.len() < total;
    (kept, cut)
}

/// The search in the published form. What that form has no field for goes in [`conditions`].
fn scope(search: &Search, phase: Phase, rows: &[Observation]) -> BuyerScope {
    let year = |row: &Observation| row.reference_date.as_ref()?.get(..4)?.parse::<i32>().ok();
    let words = [topic(search), search.needles().join(" "), format!("clase {}", digits(search))];
    let blank = BuyerScope {
        stage: phase,
        term: Str::default(),
        year: rows.iter().filter_map(year).max().unwrap_or_else(|| time::today().year()),
        department: search.department.as_ref().filter(|_| phase != Phase::Plans).map(Str::clip),
        limit: KEPT as u8,
        order: None,
        window_start: None,
        page: None,
        revision: None,
    };
    words
        .iter()
        .filter(|words| words.chars().count() >= 3)
        .map(|words| BuyerScope { term: Str::clip(words), ..blank.clone() })
        .find(|scope| scope.check().is_ok())
        .unwrap_or(blank)
}

fn digits(search: &Search) -> &str {
    search.class.as_ref().map_or("", |class| class.digits())
}

/// Conditions of the search, in words.
fn conditions(search: &Search, buyer: Option<&Observation>) -> Vec<String> {
    let mut out =
        vec![format!("La búsqueda cubre lo publicado {}{}.", since(search), place(search))];
    if let Some(class) = &search.class {
        out.push(format!("Solo incluye la categoría {class}, {}.", class.name()));
    }
    if let Some(row) = buyer {
        out.push(format!("Solo incluye registros de {}.", row.buyer_name));
    }
    out
}
