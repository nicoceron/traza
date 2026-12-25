//! The buyers of what a person sells, in the order that helps to plan a sale.

use traza_kit::{Error, Result, fmt, time};
use traza_net::Lake;
use traza_web::{
    Caller, Html, Out, Page, Query, Req, Routes, Shared, html,
    ui::{self, Cell, Choice, Column, Mark, Origin, Section, Tab, Tone, cell},
};

use super::{
    activity,
    address::{Address, Stage, YEARS, coverage, place, since, topic},
    announced,
    parts::{EXTRA, MAIN, opening, page_of, seller, step, unread, within, worth},
};
use crate::{
    buyers::{
        announced::{self as announcements, Announced},
        rhythm::{Due, Month, Rhythm},
        search::{self, Buyer, Buyers, Contracts, Order, Search},
    },
    contracts::Contract,
    places, portal,
    unspsc::{self, Class},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/customers", page)
}

/// Months ahead in which a purchase counts as soon.
const SOON: i32 = 6;

async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Page> {
    caller.require("entity:read")?;
    let search = address.search()?;
    let activity = activity::help(&caller.app, &address).await;
    if address.q.is_empty() && search.class.is_none() {
        return Ok(start(&address, &search, html! {}, activity));
    }
    if let Err(error) = search.check() {
        let help = ui::note(Tone::Warn, "Escribe algo más preciso", error.message());
        return Ok(start(&address, &search, help, activity));
    }
    let board = Board::read(&caller.app, &search, &address).await;
    let body = match address.stage() {
        Stage::Buyers => buyers(&caller.app, &address, &search, &board).await,
        Stage::Processes => announced::processes(&address, &search, &board),
        Stage::Plans => announced::plans(&address, &search, &board),
    };
    let title = format!("Quién compra {}", topic(&search));
    let mut page = Page::new(title, Section::Buyers).crumb("/customers", "Compradores");
    if let Ok(found) = &board.buyers {
        page = page.lead(summary(found, &search));
    }
    Ok(page.origins(board.origins(caller.get::<Lake>())).body(html! {
        (form(&address, &search))
        div.stack {
            (tabs(&address, &board))
            (body)
        }
        div {
            (activity)
            (ui::more("Cómo se calcula", method()))
        }
    }))
}

/// Everything a search shows. Parts nobody is looking at may still be on their way.
pub struct Board {
    pub buyers: Result<Buyers>,
    pub processes: Result<Announced>,
    pub plans: Result<Announced>,
    classes: Result<Vec<(Class, u64)>>,
}

impl Board {
    async fn read(app: &Shared, search: &Search, address: &Address) -> Self {
        let order = address.order();
        let patience = |part| if part == address.stage() { MAIN } else { EXTRA };
        let own = || (app.clone(), search.clone());
        let ((a, s), (b, t), (c, u), (d, v)) = (own(), own(), own(), own());
        let (buyers, processes, plans, classes) = tokio::join!(
            within(
                patience(Stage::Buyers),
                async move { search::buyers(a.get(), &s, order).await }
            ),
            within(patience(Stage::Processes), async move {
                announcements::processes(b.get(), &t).await
            }),
            within(patience(Stage::Plans), async move { announcements::plans(c.get(), &u).await }),
            within(EXTRA, async move { search::classes(d.get(), &v).await }),
        );
        Self { buyers, processes, plans, classes }
    }

    /// What a buying unit has bought in this search.
    pub fn buyer(&self, key: &str) -> Option<&Buyer> {
        self.buyers.as_ref().ok()?.buyers.iter().find(|buyer| buyer.key == key)
    }

    /// The open processes of a buying unit, in a few words.
    fn open(&self, key: &str) -> Option<String> {
        let items = &self.processes.as_ref().ok()?.items;
        let mine: Vec<_> = items.iter().filter(|item| item.buyer == key).collect();
        let first = mine.first()?;
        let count = fmt::count(mine.len() as u64, "proceso abierto", "procesos abiertos");
        Some(match (first.closes, mine.len()) {
            (Some(day), 1) => format!("{count}, cierra el {}", time::date(day)),
            (Some(day), _) => format!("{count}, el primero cierra el {}", time::date(day)),
            (None, _) => count,
        })
    }

    fn origins(&self, lake: &Lake) -> Vec<Origin> {
        [
            self.buyers.as_ref().ok().map(|found| &found.evidence),
            self.processes.as_ref().ok().map(|found| &found.evidence),
            self.plans.as_ref().ok().map(|found| &found.evidence),
        ]
        .into_iter()
        .flatten()
        .map(|evidence| portal::origin(lake, evidence))
        .collect()
    }
}

fn start(address: &Address, search: &Search, problem: Html, activity: Html) -> Page {
    let examples = [
        "Papelería",
        "Elementos de aseo",
        "Vigilancia",
        "Alimentación escolar",
        "Mantenimiento de vías",
        "Software",
    ];
    let examples: Vec<_> = examples.iter().map(|text| (Some(*text), (*text).to_owned())).collect();
    let segments: Vec<_> =
        unspsc::segments().map(|(code, name)| (Some(code), name.to_owned())).collect();
    Page::new("Compradores", Section::Buyers)
        .lead("Escribe qué vendes y mira qué entidades públicas lo compran, a quién y cuándo deberían volver a comprar.")
        .body(html! {
            (form(address, search))
            (problem)
            section { h2 { "Prueba con" } (ui::chips("q", None, &examples)) }
            div {
                (ui::more("Buscar por categoría", ui::chips("familia", None, &segments)))
                (activity)
                (ui::more("Qué cubre esta búsqueda", html! {
                    p { "Lo que las entidades públicas de Colombia publican en SECOP II. No incluye lo que compran las empresas privadas ni los hogares, porque ninguna fuente pública lo registra." }
                }))
            }
        })
}

/// The search line, with everything else that can change folded under what it covers.
fn form(address: &Address, search: &Search) -> Html {
    let class = search.class.as_ref();
    let mut classes: Vec<Choice> =
        unspsc::segments().map(|(code, name)| Choice::new(code, name)).collect();
    if let Some(class) = class.filter(|class| class.digits().len() > 2) {
        classes.insert(0, Choice::new(class.digits(), class.name()));
    }
    let years = [1, 2, YEARS, 5].map(|years| {
        let label = opening(&since(&Search { years, ..Search::default() }));
        Choice::new(years.to_string(), label)
    });
    html! {
        form.stack.tight method="get" action="/customers" role="search" {
            div.field {
                label for="que-vendes" { "Qué vendes" }
                div.search {
                    input type="search" id="que-vendes" name="q" value=(address.q) maxlength="120"
                        placeholder="Papelería, aseo, vigilancia" autocomplete="off";
                    button.btn.main type="submit" { "Buscar" }
                }
            }
            @if let Some(stage) = address.etapa { (ui::hidden("etapa", stage)) }
            @if let Some(order) = address.orden { (ui::hidden("orden", order)) }
            (ui::more(&coverage(search), html! {
                div.filters {
                    (ui::select("familia", "Categoría", classes).optional()
                        .placeholder("Todas las categorías").maybe(class))
                    (ui::select("dep", "Departamento de la entidad", ui::choices(places::DEPARTMENTS))
                        .optional().placeholder("Todo el país").maybe(address.dep.as_ref()))
                    (ui::select("anios", "Contratos firmados", years.into()).value(search.years))
                    div { button.btn type="submit" { "Aplicar" } }
                }
            }))
        }
    }
}

fn tabs(address: &Address, board: &Board) -> Html {
    let tab = |stage: Stage, count: Option<usize>| {
        let tab = Tab::new(address.part(stage), stage.label());
        tab.count(count.unwrap_or_default() as i64)
    };
    let announced = |found: &Result<Announced>| found.as_ref().ok().map(|found| found.items.len());
    ui::tabs(
        "Momentos de la compra",
        &[
            tab(Stage::Buyers, board.buyers.as_ref().ok().map(|found| found.buyers.len())),
            tab(Stage::Processes, announced(&board.processes)),
            tab(Stage::Plans, announced(&board.plans)),
        ],
    )
}

/// The answer in one paragraph.
fn summary(found: &Buyers, search: &Search) -> Html {
    let buyers = &found.buyers;
    let contracts: u64 = buyers.iter().map(|buyer| buyer.total.contracts).sum();
    let count = |keep: &dyn Fn(&Rhythm) -> bool| {
        buyers.iter().filter(|buyer| keep(&buyer.rhythm)).count() as u64
    };
    let soon = count(&|rhythm| rhythm.due == Due::Ahead && near(rhythm));
    let late = count(&|rhythm| rhythm.due == Due::Late);
    if buyers.is_empty() {
        return html! {
            "No aparecen contratos firmados " (since(search)) (place(search)) "."
        };
    }
    html! {
        (fmt::count(buyers.len() as u64, "entidad firmó ", "entidades firmaron "))
        (fmt::count(contracts, "contrato", "contratos")) " " (since(search)) (place(search)) ". "
        @if soon > 0 {
            strong { (fmt::count(soon, "debería", "deberían")) " volver a comprar en los próximos " (SOON) " meses" } ". "
        }
        @if late > 0 {
            (fmt::count(late, "ya debía haber comprado y no aparece.", "ya debían haber comprado y no aparecen."))
        }
    }
}

fn near(rhythm: &Rhythm) -> bool {
    let today = Month::of(time::today());
    rhythm.next.is_some_and(|next| next.since(today) <= SOON)
}

async fn buyers(app: &Shared, address: &Address, search: &Search, board: &Board) -> Html {
    let found = match &board.buyers {
        Ok(found) => found,
        Err(error) => return unread(error, "los contratos de SECOP II"),
    };
    if found.buyers.is_empty() {
        return nothing(address, search);
    }
    let (shown, page, pages) = page_of(&found.buyers, address.pagina);
    let proof = proof(app, search, shown).await;
    let rows = shown.iter().map(|buyer| {
        let mine: Vec<&Contract> =
            proof.iter().flat_map(|proof| proof.of_buyer(&buyer.key)).collect();
        let whole = proof.as_ref().is_some_and(Contracts::complete);
        let mut buyer = buyer.clone();
        if whole {
            buyer.count_from(mine.iter().copied());
        }
        row(address, &buyer, mine.first().copied(), board.open(&buyer.key))
    });
    let columns = [
        Column::new("Entidad"),
        Column::new("Siguiente compra"),
        Column::new("Último contrato"),
        Column::num("Valor de sus contratos"),
    ];
    html! {
        @if !found.evidence.complete {
            (ui::note(Tone::Warn, "La lista está incompleta", "Hay más compras de las que se pueden leer de una vez. Agrega una palabra, una categoría o un departamento."))
        }
        div.row.between {
            (narrower(search, board))
            (sorting(address.order()))
        }
        (ui::table(columns).caption(address.order().caption()).rows(rows))
        (ui::pager_for(page, pages))
    }
}

/// The contracts of the buyers in view, which say who sells to them today. The page can do
/// without them.
async fn proof(app: &Shared, search: &Search, shown: &[Buyer]) -> Option<Contracts> {
    let keys: Vec<String> = shown.iter().map(|buyer| buyer.key.clone()).collect();
    let (app, search) = (app.clone(), search.clone());
    let read = async move { search::contracts_of(app.get(), &search, &keys).await };
    let read = within(EXTRA, read).await;
    read.inspect_err(|error: &Error| tracing::warn!(%error, "contracts of buyers not read")).ok()
}

fn row(
    address: &Address,
    buyer: &Buyer,
    latest: Option<&Contract>,
    open: Option<String>,
) -> Vec<Cell> {
    let href = address.link(&format!("/customers/{}", step(&buyer.key)), &[]);
    let place = [buyer.city.as_deref(), buyer.department.as_deref()];
    let mut place: Vec<&str> = place.into_iter().flatten().collect();
    place.dedup();
    let contracts = fmt::count(buyer.total.contracts, "contrato", "contratos");
    vec![
        cell(html! {
            a href=(href) { (buyer.name) }
            @if !place.is_empty() { small { (place.join(", ")) } }
            @if let Some(open) = open { small { a href={ (href) "#procesos" } { (open) } } }
        }),
        cell(expected(&buyer.rhythm)),
        cell(html! {
            @if let Some(day) = buyer.last { (time::date(day)) }
            @if let Some(contract) = latest { small { (seller(&contract.supplier)) } }
        }),
        cell(html! { (worth(&buyer.total, false)) small { (contracts) } }),
    ]
}

/// When the next purchase is expected, and the rhythm behind it.
pub fn expected(rhythm: &Rhythm) -> Html {
    let month = rhythm.next.map(Month::long).unwrap_or_default();
    html! {
        @match rhythm.due {
            Due::Ahead if rhythm.firm => {
                (ui::mark(if near(rhythm) { Mark::Due } else { Mark::Open }, &opening(&month)))
            }
            Due::Ahead => (ui::mark(Mark::Open, &format!("Quizá en {month}"))),
            Due::Late => (ui::mark(Mark::Due, &format!("Se esperaba en {month}"))),
            Due::Stopped => (ui::mark(Mark::Stop, "Quizá dejó de comprar")),
            Due::Unknown => span.muted { "Sin estimación" },
        }
        small { (rhythm.brief()) }
    }
}

/// Categories inside the answer, to leave out what the words found by accident.
fn narrower(search: &Search, board: &Board) -> Html {
    let Ok(classes) = &board.classes else { return html! { span {} } };
    let chosen = search.class.as_ref().map(Class::digits);
    if classes.len() < 2 && chosen.is_none() {
        return html! { span {} };
    }
    let mut options = Vec::new();
    if chosen.is_some() {
        options.push((None, "Todas las categorías".to_owned()));
    }
    options.extend(classes.iter().take(3).map(|(class, count)| {
        (Some(class.digits()), format!("{} ({})", class.name(), fmt::int(*count)))
    }));
    if let Some((class, digits)) = search.class.as_ref().zip(chosen)
        && !options.iter().any(|(code, _)| *code == Some(digits))
    {
        options.push((Some(digits), class.name()));
    }
    ui::chips("familia", chosen, &options)
}

fn sorting(current: Order) -> Html {
    let link = |order: Order| {
        let value = (order != Order::Soon).then_some(order.as_str());
        Req::current().map(|req| req.with_param("orden", value)).unwrap_or_default()
    };
    ui::menu(
        &format!("Orden, {}", super::parts::inside(current.label())),
        html! {
            @for order in Order::ALL {
                a href=(link(*order)) aria-current=[(*order == current).then_some("true")] { (order.label()) }
            }
        },
    )
}

/// What to try when nobody bought it.
fn nothing(address: &Address, search: &Search) -> Html {
    let wide = Address { anios: Some(5), ..address.clone() };
    let country = Address { dep: None, ..address.clone() };
    let every = Address { familia: None, ..address.clone() };
    ui::empty(
        "Nadie firmó contratos así en SECOP II",
        "Prueba con una palabra más general o amplía la búsqueda. También puede haber procesos abiertos o planes de compra.",
        html! {
            @if search.department.is_some() { (ui::small_btn(&country.link("/customers", &[]), "Buscar en todo el país")) }
            @if search.class.is_some() && !address.q.is_empty() { (ui::small_btn(&every.link("/customers", &[]), "Buscar en todas las categorías")) }
            @if search.years < 5 { (ui::small_btn(&wide.link("/customers", &[]), "Buscar en los últimos cinco años")) }
        },
    )
}

fn method() -> Html {
    html! {
        ul {
            li { "Cuentan los contratos firmados en SECOP II cuya descripción tiene todas las palabras. No importan las tildes, las mayúsculas ni los plurales." }
            li { "No cuentan los borradores ni los contratos cancelados. Un contrato que la fuente repite se cuenta una vez." }
            li { "La siguiente compra es una estimación de Traza. Mira en qué meses compró la entidad y supone que mantiene ese ritmo. Dos compras dan una pista y tres o más dan una estimación." }
            li { "Los contratos de meses seguidos cuentan como una sola compra." }
            li { "El valor es el que registra el contrato en pesos. No es lo que la entidad pagó." }
            li { "Una institución puede comprar con varias cuentas de SECOP II. Cada cuenta aparece aparte, porque compra por su lado." }
            li { "Que las palabras coincidan no prueba que tu producto cumpla lo que piden. Abre los contratos antes de decidir." }
        }
    }
}
