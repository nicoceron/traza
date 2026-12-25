//! Who can supply something: companies that already sold it to the State, companies with a
//! name or a number, and companies registered under an activity.

mod address;
mod choose;
mod named;
mod sold;

use traza_kit::{
    Error, Result, nit,
    text::{capital, slug},
};
use traza_net::Evidence;
use traza_source::capability;
use traza_web::{
    Caller, Html, Out, Page, Query, Response, Routes, Shared,
    axum::response::IntoResponse,
    html, redirect,
    ui::{self, Choice, Column, Section, Tab, Tone},
};

pub use address::Purpose;
use address::{Address, View};
use choose::Choosing;
pub use choose::verify_href;
pub use named::status;

use super::{
    address::{YEARS, coverage, since, topic},
    files,
    parts::{EXTRA, MAIN, notice, on_pause, sourced, step, unread, within},
};
use crate::{
    buyers::search::{self, Search},
    companies::{
        Answer, Asked, Company,
        known::{self, Opened},
        name_of, place_of,
        sellers::{Sellers, sellers},
        trade::{Trade, trade},
    },
    places,
    unspsc::Class,
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/suppliers", page).page("/suppliers/archivo", file).merge(choose::routes())
}

/// The list in view, as a file.
async fn file(caller: Caller, Query(address): Query<Address>) -> Out<Response> {
    caller.require("entity:read")?;
    let search = address.search()?;
    let first = address.vista.unwrap_or_else(|| address.suggested());
    let board = Board::read(&caller.app, &address, &search, first).await;
    let view = board.view(&address, first);
    let words = if address.text().is_empty() { topic(&search) } else { address.text().into() };
    let name = |what: &str| format!("{what}-{}", slug(&words));
    let format = address.formato;
    Ok(match view {
        View::Sold => {
            let found = board.sold.ok_or_else(vague)??;
            let sheet = files::sellers(&found.sellers);
            files::send(&caller, format, &name("proveedores"), sheet, [&found.evidence])?
        }
        View::Named => {
            let found = board.named.ok_or_else(vague)??.nothing_read()?;
            let read = found.readings.iter().filter_map(|(_, read)| read.as_ref().ok());
            let sheet = files::companies(named::once_each(&found));
            files::send(&caller, format, &name("empresas"), sheet, read.map(|read| &read.evidence))?
        }
        View::Trade => {
            let found = board.trade.ok_or_else(vague)??;
            let words = address.actividad.as_deref().unwrap_or(&words);
            let name = format!("empresas-actividad-{}", slug(words));
            let each = found.companies.iter().map(|company| (&*company.name, company));
            let sheet = files::companies(each);
            files::send(&caller, format, &name, sheet, [&found.evidence])?
        }
    })
}

/// Words that no source can be asked about.
fn vague() -> Error {
    Error::validation(Some("q".into()), "SEARCH_TOO_SHORT")
}

async fn page(caller: Caller, Query(address): Query<Address>) -> Out<Response> {
    caller.require("entity:read")?;
    if let Some(company) = &address.candidate {
        return Ok(redirect(format!("/suppliers/{}", step(company))));
    }
    let choosing = Choosing::read(&caller, &address).await?;
    if address.is_empty() {
        let pause = on_pause(&caller.app, &[capability::BUYERS, capability::DIRECTORY]);
        return Ok(start(&caller, &address, &choosing, pause)?.into_response());
    }
    if let Some(error) = address.wrong_number() {
        let help = notice(Tone::Warn, "Revisa el número", error.message());
        return Ok(start(&caller, &address, &choosing, help)?.into_response());
    }
    let search = address.search()?;
    let first = address.vista.unwrap_or_else(|| address.suggested());
    let board = Board::read(&caller.app, &address, &search, first).await;
    if !board.asked() {
        let help = notice(
            Tone::Warn,
            "Escribe algo más preciso",
            "Usa al menos una palabra de tres letras, o los nueve números del NIT.",
        );
        return Ok(start(&caller, &address, &choosing, help)?.into_response());
    }
    let view = board.view(&address, first);
    let body = board.list(&caller.app, &address, &search, view, &choosing).await;
    let (title, lead) = board.heading(&address, &search, view);
    let mut page = Page::new(title, Section::Suppliers).crumb("/suppliers", "Proveedores");
    if let Some(lead) = lead {
        page = page.lead(lead);
    }
    let some = board.count(view).is_some_and(|count| count > 0) || !address.empresa.is_empty();
    let picks = some && !choosing.verifies();
    let body = html! {
        (form(&address, &search, view, &board))
        div.split[picks] {
            div.stack {
                (board.tabs(&address, view))
                (body)
                (ui::more("Cómo leer esta lista", method()))
            }
            @if picks { aside { (choosing.form()) } }
        }
    };
    Ok(sourced(page, caller.get(), board.evidence(view), body).into_response())
}

/// What each view found. `None` when the words cannot be asked that way.
struct Board {
    sold: Option<Result<Sellers>>,
    named: Option<Result<Answer>>,
    trade: Option<Result<Trade>>,
    classes: Result<Vec<(Class, u64)>>,
}

impl Board {
    async fn read(app: &Shared, address: &Address, search: &Search, first: View) -> Self {
        let patience = |view| if view == first { MAIN } else { EXTRA };
        let asked = address.asked();
        let number = matches!(asked, Some(Asked::Nit(_))) || address.suggested() == View::Trade;
        let sells = !number && search.check().is_ok();
        let codes: Vec<String> =
            address.activities().iter().map(|(code, _)| (*code).to_owned()).collect();
        let (order, chamber) = (address.order(), address.camara.clone());
        let own = || (app.clone(), search.clone());
        let ((a, s), (b, t), (c, _), (d, _)) = (own(), own(), own(), own());
        let sold = async {
            let read = async move { sellers(&a, &s, order).await };
            if sells { Some(within(patience(View::Sold), read).await) } else { None }
        };
        let classes = async {
            if !sells {
                return Ok(Vec::new());
            }
            within(EXTRA, async move { search::classes(&b, &t).await }).await
        };
        let named = async {
            let asked = asked?;
            let read = async move { known::ask(&c, &asked).await };
            Some(within(patience(View::Named), read).await)
        };
        let trade = async {
            if codes.is_empty() {
                return None;
            }
            let read = async move { trade(&d, &codes, chamber.as_deref()).await };
            Some(within(patience(View::Trade), read).await)
        };
        let (sold, classes, named, trade) = tokio::join!(sold, classes, named, trade);
        Self { sold, named, trade, classes }
    }

    fn asked(&self) -> bool {
        self.sold.is_some() || self.named.is_some() || self.trade.is_some()
    }

    /// What the directories said, when at least one answered.
    fn answered(&self) -> Option<&Answer> {
        self.named.as_ref()?.as_ref().ok().filter(|found| found.answered())
    }

    /// Companies in a view. `None` when it was not asked or could not be read.
    fn count(&self, view: View) -> Option<u64> {
        match view {
            View::Sold => self.sold.as_ref()?.as_ref().ok().map(|found| found.sellers.len() as u64),
            View::Named => self.answered().map(|found| named::count(found) as u64),
            View::Trade => self.trade.as_ref()?.as_ref().ok().map(Trade::total),
        }
    }

    fn has(&self, view: View) -> bool {
        match view {
            View::Sold => self.sold.is_some(),
            View::Named => self.named.is_some(),
            View::Trade => self.trade.is_some(),
        }
    }

    /// The view to show: the one asked for or suggested, unless it is empty and another is not.
    fn view(&self, address: &Address, first: View) -> View {
        let full = |view: &View| self.count(*view).is_some_and(|count| count > 0);
        let fits = address.vista.is_some() || self.count(first) != Some(0);
        if self.has(first) && fits {
            return first;
        }
        let views = || View::ALL.iter().copied();
        let suggested = Some(first).filter(|first| self.has(*first));
        let other = || views().find(|view| self.has(*view));
        views().find(full).or(suggested).or_else(other).unwrap_or(first)
    }

    async fn list(
        &self,
        app: &Shared,
        address: &Address,
        search: &Search,
        view: View,
        choosing: &Choosing,
    ) -> Html {
        match view {
            View::Sold => match &self.sold {
                Some(Ok(found)) => {
                    sold::list(app, address, search, found, &self.classes, choosing).await
                }
                Some(Err(error)) => unread(error, "los contratos de SECOP II"),
                None => html! {},
            },
            View::Named => match &self.named {
                Some(Ok(found)) => html! {
                    (named::list(found, address.pagina, choosing))
                    @if !found.answered() { (kept(app, address)) }
                },
                Some(Err(error)) => html! {
                    (unread(error, "los directorios de empresas"))
                    (kept(app, address))
                },
                None => html! {},
            },
            View::Trade => match &self.trade {
                Some(Ok(found)) => {
                    let chosen = address.actividad.as_deref();
                    let activities = address.activities();
                    named::trade(found, &activities, chosen, address.pagina, choosing)
                }
                Some(Err(error)) => unread(error, "el registro mercantil"),
                None => html! {},
            },
        }
    }

    fn heading(&self, address: &Address, search: &Search, view: View) -> (String, Option<Html>) {
        match (view, address.asked()) {
            (View::Sold, _) => {
                let lead = self.sold.as_ref().and_then(|found| found.as_ref().ok());
                let title = format!("Quién vende {}", topic(search));
                (title, lead.map(|found| sold::summary(found, search)))
            }
            (View::Named, asked) => {
                let title = match asked {
                    Some(Asked::Nit(base)) => format!("NIT {}", nit::display(&base)),
                    _ => format!("Empresas llamadas {}", address.text()),
                };
                (title, self.answered().map(named::summary))
            }
            (View::Trade, _) => {
                let lead = self.trade.as_ref().and_then(|found| found.as_ref().ok());
                let activities = address.activities();
                let lead = lead.map(|found| named::trade_summary(found, &activities));
                ("Empresas por actividad".into(), lead)
            }
        }
    }

    fn tabs(&self, address: &Address, current: View) -> Html {
        let tab = |view: &View| {
            let tab = Tab::new(address.part(*view, current), view.label());
            tab.count(self.count(*view).unwrap_or_default() as i64)
        };
        let tabs: Vec<Tab> = View::ALL.iter().filter(|view| self.has(**view)).map(tab).collect();
        html! { @if tabs.len() > 1 { (ui::tabs("De dónde sale la lista", &tabs)) } }
    }

    fn evidence(&self, view: View) -> Vec<&Evidence> {
        match view {
            View::Sold => self.sold.iter().flatten().map(|found| &found.evidence).collect(),
            View::Trade => self.trade.iter().flatten().map(|found| &found.evidence).collect(),
            View::Named => {
                let read = self.named.iter().flatten().flat_map(|found| &found.readings);
                read.filter_map(|(_, read)| Some(&read.as_ref().ok()?.evidence)).collect()
            }
        }
    }
}

/// What earlier readings left about the company asked for by its number.
fn kept(app: &Shared, address: &Address) -> Html {
    let Some(Asked::Nit(nit)) = address.asked() else { return html! {} };
    let kept = known::remembered(app, &nit).unwrap_or_default();
    html! {
        @if let Some(name) = name_of(&kept) {
            p { "Traza guarda lo que leyó antes de " a href={ "/suppliers/" (nit) } { (name) } "." }
        }
    }
}

/// The question, before anything is searched.
fn start(caller: &Caller, address: &Address, choosing: &Choosing, problem: Html) -> Result<Page> {
    let (title, lead) = match address.para {
        Some(Purpose::Compare) => (
            "Elegir empresas para comparar",
            "Busca por lo que venden, por su nombre o por su NIT. Marca entre dos y diez.",
        ),
        Some(Purpose::Verify) => {
            ("Elegir la empresa que vas a verificar", "Búscala por su nombre o por su NIT.")
        }
        None => (
            "Proveedores",
            "Escribe qué necesitas y mira quién ya se lo vende al Estado. También puedes buscar una empresa por su nombre o por su NIT.",
        ),
    };
    let examples =
        ["Papelería", "Elementos de aseo", "Vigilancia", "Café", "Mantenimiento de vías"];
    let examples: Vec<_> = examples.iter().map(|text| (Some(*text), (*text).to_owned())).collect();
    let recent = recent(caller)?;
    let some = !recent.is_empty() || !address.empresa.is_empty();
    let picks = some && !choosing.verifies();
    Ok(Page::new(title, Section::Suppliers).lead(lead).body(html! {
        (form(address, &Search { years: YEARS, ..Search::default() }, View::Named, &Board::empty()))
        (problem)
        div.split[picks] {
            div.stack {
                @if !choosing.verifies() {
                    section { h2 { "Prueba con" } (ui::chips("q", None, &examples)) }
                }
                @if !recent.is_empty() {
                    section {
                        h2 { "Las que abriste hace poco" }
                        (recents(&recent, choosing))
                    }
                }
                (ui::more("Qué cubre esta búsqueda", method()))
            }
            @if picks { aside { (choosing.form()) } }
        }
    }))
}

impl Board {
    fn empty() -> Self {
        Self { sold: None, named: None, trade: None, classes: Ok(Vec::new()) }
    }
}

/// Companies this workspace opened last, each with what Traza keeps about it.
fn recent(caller: &Caller) -> Result<Vec<(Opened, Vec<Company>)>> {
    let opened = known::recent(caller, "", 6)?.into_iter();
    let kept = |company: &Opened| known::remembered(&caller.app, &company.nit);
    opened.map(|company| kept(&company).map(|kept| (company, kept))).collect()
}

fn recents(recent: &[(Opened, Vec<Company>)], choosing: &Choosing) -> Html {
    let mut columns = vec![Column::new("Empresa"), Column::new("Dónde está")];
    if choosing.verifies() {
        columns.push(Column::fit(""));
    }
    let row = |(opened, kept): &(Opened, Vec<Company>)| {
        let main = kept.first();
        let link = html! {
            a href={ "/suppliers/" (opened.nit) } { (opened.name) }
            small { "NIT " (nit::display(&opened.nit)) }
        };
        let mut cells = vec![
            ui::cell(choosing.pick(main, &opened.name, link)),
            ui::cell(place_of(kept).unwrap_or_default()),
        ];
        if choosing.verifies() {
            cells.push(ui::cell(choosing.verify(main, false)));
        }
        cells
    };
    html! { (ui::table(columns).label("Las que abriste hace poco").rows(recent.iter().map(row))) }
}

/// The search line, with what else can change folded under it.
fn form(address: &Address, search: &Search, view: View, board: &Board) -> Html {
    html! {
        form.stack.tight method="get" action="/suppliers" role="search" aria-label="Proveedores" {
            div.field {
                label for="que-necesitas" { "Qué necesitas o qué empresa buscas" }
                div.search {
                    input type="search" id="que-necesitas" name="q" value=(address.q) maxlength="120"
                        placeholder="Papelería, 999000101 o Papeles del Llano" autocomplete="off";
                    button.btn.main type="submit" { "Buscar" }
                }
            }
            @if let Some(purpose) = address.para { (ui::hidden("para", purpose)) }
            @for id in &address.empresa { (ui::hidden("empresa", id)) }
            @match (view, &board.trade) {
                (View::Sold, _) => (ui::more(&coverage(search), contracts_filter(address, search))),
                (View::Trade, Some(Ok(found))) => (chamber_filter(address, found)),
                _ => {}
            }
        }
    }
}

fn contracts_filter(address: &Address, search: &Search) -> Html {
    let years = [1, 2, YEARS, 5].map(|years| {
        let label = capital(&since(&Search { years, ..Search::default() }));
        Choice::new(years.to_string(), label)
    });
    html! {
        div.filters {
            @if let Some(class) = &address.familia { (ui::hidden("familia", class)) }
            (ui::select("dep", "Departamento de la entidad", ui::choices(places::DEPARTMENTS))
                .optional().placeholder("Todo el país").maybe(address.dep.as_ref()))
            (ui::select("anios", "Contratos firmados", years.into()).value(search.years))
            div { button.btn type="submit" { "Aplicar" } }
        }
    }
}

fn chamber_filter(address: &Address, found: &Trade) -> Html {
    html! {
        div.filters {
            (ui::hidden("vista", View::Trade))
            @if let Some(code) = &address.actividad { (ui::hidden("actividad", code)) }
            (ui::select("camara", "Cámara de comercio", named::chambers(found))
                .optional().placeholder("Todo el país").maybe(address.camara.as_ref()))
            div { button.btn type="submit" { "Aplicar" } }
        }
    }
}

fn method() -> Html {
    html! {
        ul {
            li { "Los contratos vienen de SECOP II. Cuentan los firmados cuya descripción tiene todas las palabras, sin borradores ni cancelados." }
            li { "Los nombres se buscan en el registro mercantil, en los proveedores de SECOP II y en las empresas más grandes que publica Supersociedades. Del registro mercantil solo se leen sociedades, así que las fundaciones y las cooperativas no aparecen." }
            li { "Dos empresas con el mismo nombre y distinto NIT son empresas distintas, y aparecen aparte." }
            li { "Haberle vendido al Estado muestra experiencia. No prueba calidad, ni precio, ni que hoy tenga existencias." }
            li { "Una empresa que solo vende a privados no aparece por lo que vende. Búscala por su nombre, por su NIT o por su actividad." }
        }
    }
}
