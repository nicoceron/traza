//! Reviews of many companies: the last ones, and what became of each company in one of them.

use serde::Deserialize;
use traza_cases::{Cases, ui::href};
use traza_db::{Names, Tx};
use traza_kit::{Error, Result, choice, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, on_paper, redirect,
    ui::{self, Column, Mark},
};

use super::{BATCHES, button, inner, listing, new_batch::NEW, review::by_hand, words};
use crate::{
    api::sent,
    batch::{
        self, Batch, BatchState, ItemState, Order, Recent,
        export::{self, Format},
        intake::says,
        results::{Line, Shown, lines},
        unattended::{self, Standing},
    },
    said::Said,
    store::{self, WRITE},
};

const EACH: usize = 25;

pub fn routes() -> Routes {
    Routes::new()
        .page("/work/lotes", list)
        .page("/work/lotes/{batch}", one)
        .page("/work/lotes/{batch}/descargar", download)
        .form("/work/lotes/{batch}/detener", stop)
        .form("/work/lotes/{batch}/seguir", go_on)
        .form("/work/lotes/{batch}/reintentar", again)
}

fn place(id: &str) -> String {
    format!("/work/lotes/{id}")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Turn {
    cursor: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Looking {
    ver: Option<Shown>,
}

choice! {
    enum Download { Excel = "xlsx" => "Excel", Csv = "csv" => "CSV", Json = "json" => "JSON" }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default = "excel")]
    formato: Download,
}

fn excel() -> Download {
    Download::Excel
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Turn, Looking, Wanted, Nothing);

async fn list(caller: Caller, Query(turn): Query<Turn>) -> Out<Page> {
    let opens = caller.can("case:create") && caller.can(WRITE);
    let start = || html! { @if opens { (ui::main_btn(NEW, "Revisar varias empresas")) } };
    Ok(caller.read(|tx| {
        let (batches, next) = batch::recent(tx, turn.cursor, EACH)?;
        if batches.is_empty() && turn.cursor.is_none() {
            return listing(tx, "Revisiones", ui::empty(
                "Revisa muchas empresas de una vez",
                "Pega una lista de NIT o sube tu archivo de proveedores. Traza abre los casos y dice en qué listas oficiales aparecen.",
                start(),
            ));
        }
        let columns = ["Revisión", "Estado", "Empresas", "Empezó"];
        let rows = batches.iter().map(|batch| vec![
            ui::cell(html! { a href=(place(&batch.batch_id)) { (batch.title) } }),
            ui::cell(words::batch(batch.state)),
            ui::cell(progress(batch)),
            ui::cell(words::moment(batch.created_at)),
        ]);
        let body = html! {
            (ui::table(columns).label("Revisiones").rows(rows))
            (ui::pager(next.map(|next| next.to_string()).as_deref()))
        };
        Ok(listing(tx, "Revisiones", body)?.actions(start()))
    })?)
}

fn progress(batch: &Recent) -> Html {
    html! {
        @if batch.done == batch.companies { (fmt::int(batch.companies)) }
        @else { (fmt::int(batch.done)) " de " (fmt::int(batch.companies)) }
        @if batch.failed > 0 {
            small { (fmt::count(batch.failed, "no se pudo revisar", "no se pudieron revisar")) }
        }
    }
}

/// Everything that the page of a batch draws.
struct Sheet {
    batch: Batch,
    lines: Vec<Line>,
    standing: Option<Standing>,
    /// It has companies left and nobody is going on with it.
    idle: bool,
    rules: String,
    names: Names,
}

impl Sheet {
    fn open(caller: &Caller, tx: &Tx, id: &str) -> Result<Self> {
        let cases = caller.get::<Cases>();
        let batch = batch::saved(tx, id)?;
        Ok(Self {
            lines: lines(tx, cases, &batch)?,
            standing: unattended::standing(tx, id)?,
            idle: unattended::idle(caller, tx, id)?,
            rules: words::rules(tx, cases, &batch.policy_version),
            names: tx.names()?,
            batch,
        })
    }

    fn count(&self, shown: Shown) -> usize {
        self.lines.iter().filter(|line| shown.has(line)).count()
    }

    /// Somebody can close the page and it goes on.
    fn running(&self) -> bool {
        !self.batch.state.over() && !self.idle
    }
}

async fn one(caller: Caller, Path(id): Path<String>, Query(looking): Query<Looking>) -> Out<Page> {
    let sheet = caller.read(|tx| Sheet::open(&caller, tx, &id))?;
    let (lists, closed) =
        by_hand(&caller, sheet.lines.iter().filter_map(|line| line.said.as_ref()));
    let writes = caller.can(WRITE);
    let batch = &sheet.batch;
    Ok(inner(&batch.title, BATCHES)
        .actions(html! {
            @if on_paper() {
                (ui::btn(&format!("{}/descargar", place(&id)), "Abrir en Excel"))
            } @else {
                (ui::menu("Descargar", html! {
                    a href={ (place(&id)) "/descargar" } download { "Excel, con los resultados" }
                    a href={ (place(&id)) "/descargar?formato=csv" } download { "CSV, para otros programas" }
                    a href={ (place(&id)) "/descargar?formato=json" } download { "JSON, para otros programas" }
                }))
            }
            @if writes {
                (ui::btn(&format!("/work/seguimientos/nuevo?lote={id}"), "Vigilar estas empresas"))
                (ui::btn(&format!("/work/portafolios/nuevo?lote={id}"), "Guardar como portafolio"))
            }
        })
        .body(html! {
            div id="lote" .stack data-poll=[sheet.running().then_some("2000")] {
                (stands(&sheet, writes))
                (filters(&sheet, looking.ver))
                (table(&sheet, looking.ver, &closed))
            }
            (lists)
            (about(&sheet))
        }))
}

/// Where the review is, in a sentence, and what can be done with it.
fn stands(sheet: &Sheet, writes: bool) -> Html {
    let batch = &sheet.batch;
    let all = sheet.lines.len();
    let done = sheet.lines.iter().filter(|line| line.asked()).count();
    let companies = |count: usize| fmt::count(count as i64, "empresa", "empresas");
    let act = |path: &str, text: &str, class: &str| {
        let action = format!("{}/{path}", place(&batch.batch_id));
        html! { @if writes { (button(&action, html! {}, text, class)) } }
    };
    let failed = sheet.count(Shown::Failed);
    html! {
        @if sheet.running() {
            p.big data-say { "Van " (done) " de " (companies(all)) ". Puedes cerrar esta página, la revisión sigue sola." }
            (act("detener", "Detener", ""))
        } @else if sheet.idle {
            p.big { "Faltan " (all - done) " de " (companies(all)) "." }
            @if let Some(code) = sheet.standing.as_ref().and_then(|run| run.stopped_code.as_deref()) {
                p { "Se detuvo. " (words::reason(code)) @if code.contains("BUDGET") { " " a href="/usage" { "Ver el consumo" } } }
            }
            (act("seguir", "Seguir con las que faltan", "main"))
        } @else {
            (verdict(sheet))
            @match batch.state {
                BatchState::Cancelled => {
                    p { "Se detuvo con " (done) " de " (companies(all)) " revisadas." }
                    (act("reintentar", "Seguir con las que faltan", ""))
                }
                _ if failed > 0 => (act("reintentar", &format!("Reintentar {}", if failed == 1 { "la que falló".into() } else { format!("las {failed} que fallaron") }), "")),
                _ => {}
            }
        }
    }
}

/// The answer that somebody came for. Finding nothing never reads as approval.
fn verdict(sheet: &Sheet) -> Html {
    let open = sheet.count(Shown::Open) as i64;
    let on = sheet.count(Shown::On) as i64;
    let clean = sheet.count(Shown::Clean) as i64;
    html! {
        p.big {
            @if open > 0 {
                strong { (fmt::count(open, "empresa tiene una posible coincidencia", "empresas tienen posibles coincidencias")) }
                ". Compara los datos antes de decidir."
            } @else if on > 0 {
                strong { (fmt::count(on, "empresa está en alguna lista", "empresas están en alguna lista")) }
                " y ya alguien lo confirmó."
            } @else if clean == 1 {
                "La empresa revisada no aparece en las listas que Traza leyó."
            } @else if clean > 0 {
                "Ninguna de las " (clean) " empresas revisadas aparece en las listas que Traza leyó."
            } @else {
                "Las listas todavía no han respondido por ninguna empresa."
            }
        }
    }
}

fn filters(sheet: &Sheet, current: Option<Shown>) -> Html {
    let mut options = vec![(None, format!("Todas ({})", sheet.lines.len()))];
    for shown in Shown::ALL {
        let count = sheet.count(*shown);
        if count > 0 || current == Some(*shown) {
            options.push((Some(shown.as_str()), format!("{} ({count})", shown.label())));
        }
    }
    if options.len() < 3 && current.is_none() {
        return html! {};
    }
    ui::chips("ver", current.map(Shown::as_str), &options)
}

fn table(sheet: &Sheet, current: Option<Shown>, by_hand: &[&str]) -> Html {
    let lines = sheet.lines.iter().filter(|line| current.is_none_or(|shown| shown.has(line)));
    let columns =
        [Column::new("Empresa"), Column::new("Qué dicen las listas"), Column::fit("Leídas")];
    let table = ui::table(columns).label("Empresas").rows(lines.map(|line| {
        vec![
            ui::cell(match &line.said {
                Some(said) => company(said, line.written.as_deref()),
                None => html! { span.muted { "Un caso que no puedes abrir" } },
            }),
            ui::cell(answer(line, by_hand)),
            ui::cell(match line.said.as_ref().and_then(|said| said.read_at) {
                Some(at) => words::moment(at),
                None => html! { span.muted { "Todavía no" } },
            }),
        ]
    }));
    html! { (table) }
}

fn company(said: &Said, written: Option<&str>) -> Html {
    let number = said.nit.as_deref();
    let digits = |text: &str| text.chars().filter(char::is_ascii_digit).collect::<String>();
    // The number with other dots, or without its last digit, is still the number.
    let same = |text: &str| {
        number.is_some_and(|number| {
            let (number, text) = (digits(number), digits(text));
            text.len() >= 9 && number.starts_with(&text)
        })
    };
    let written =
        written.filter(|text| **text != *said.case_id && !same(text) && !says(text, &said.company));
    html! {
        a href=(href(&said.case_id, "verificaciones")) { (said.company) }
        @if let Some(number) = number { small { "NIT " (number) } }
        @if let Some(text) = written { small { "Escribiste " (text) } }
    }
}

fn answer(line: &Line, by_hand: &[&str]) -> Html {
    let said = line.said.as_ref().map(|said| words::verdict(said, by_hand));
    match line.item.state {
        ItemState::Succeeded => html! { (said.unwrap_or_default()) },
        ItemState::Running => ui::mark(Mark::Half, "Revisando"),
        ItemState::Failed => html! {
            (ui::mark(Mark::Due, ItemState::Failed.label()))
            small { (line.item.error_code.as_deref().map(words::reason).unwrap_or_default()) }
            @if line.said.as_ref().is_some_and(|said| !said.open.is_empty()) { (said.unwrap_or_default()) }
        },
        ItemState::Cancelled => ui::mark(Mark::Stop, "Sin revisar"),
        ItemState::Pending | ItemState::Duplicate => {
            ui::mark(Mark::Open, ItemState::Pending.label())
        }
    }
}

/// Who asked for it, when and with which rules.
fn about(sheet: &Sheet) -> Html {
    let batch = &sheet.batch;
    let who = sheet.standing.as_ref().map(|run| sheet.names.of(&run.asked_by).to_owned());
    let mut facts = vec![("Empezó", html! { (time::moment(batch.created_at)) })];
    if let Some(who) = who {
        facts.push(("La pidió", html! { (who) }));
    }
    facts.push(("Reglas", html! { (sheet.rules) }));
    ui::facts(facts)
}

async fn download(
    caller: Caller,
    Path(id): Path<String>,
    Query(wanted): Query<Wanted>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let file = caller.write(|tx| {
        let plain = |format| export::export(tx, &id, batch::saved(tx, &id)?.version, format);
        match wanted.formato {
            Download::Excel => export::workbook(tx, cases, &id),
            Download::Csv => plain(Format::Csv),
            Download::Json => plain(Format::Json),
        }
    })?;
    Ok(sent(file))
}

async fn stop(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, _): Form<Nothing>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        let batch = batch::saved(tx, &id)?;
        if !batch.state.over() {
            batch::command(tx, cases, &id, Order::Cancel, batch.version, &key)?;
        }
        Ok(())
    })?;
    Ok(redirect(place(&id)))
}

/// Goes on by itself in the name of whoever asks for it.
fn follow(caller: &Caller, id: &str, order: impl FnOnce(&Tx) -> Result<()>) -> Result<Response> {
    let tenant = caller.write(|tx| {
        order(tx)?;
        unattended::begin(tx, id)?;
        Ok(tx.tenant()?.to_owned())
    })?;
    unattended::start(&caller.app, &tenant, id, &caller.viewer.principal);
    Ok(redirect(place(id)))
}

async fn go_on(caller: Caller, Path(id): Path<String>, Form(_, _): Form<Nothing>) -> Out<Response> {
    Ok(follow(&caller, &id, |tx| {
        store::scope(tx, WRITE)?;
        if batch::saved(tx, &id)?.state.over() { Err(over()) } else { Ok(()) }
    })?)
}

fn over() -> Error {
    Error::conflict("BATCH_OVER", "Esta revisión ya terminó.")
}

async fn again(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, _): Form<Nothing>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    Ok(follow(&caller, &id, |tx| {
        let batch = batch::saved(tx, &id)?;
        if batch.state.over() {
            batch::command(tx, cases, &id, Order::Resume, batch.version, &key)?;
        }
        Ok(())
    })?)
}
