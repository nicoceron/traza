//! One company: who it is, what it sold to the State, with whom it works and what nobody can
//! tell from public sources.

mod about;
mod delivered;
mod related;

use std::time::Duration;

use serde::Deserialize;
use traza_kit::{Error, Result, Str, fmt, nit, text::slug, time, unchecked};
use traza_net::Evidence;
use traza_reports::tabular::Format;
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Response, Routes, Shared, Topic,
    axum::response::IntoResponse,
    follow, html, redirect,
    ui::{self, Section},
};

use super::{
    files,
    parts::{EXTRA, MAIN, sourced, unread_all, within},
    suppliers::{Purpose, verify_href},
};
use crate::{
    buyers::{rhythm::Month, search::key_of},
    companies::{
        Described,
        bids::{Bids, bids},
        delivered::{Delivered, delivered as read_delivered},
        describe, known,
        partners::{Partners, partners},
        procurement::{Period, accounts},
        shops::{Shops, shops},
    },
    life,
};

pub(super) use about::unread_directories;

pub(super) fn routes() -> Routes {
    Routes::new().page("/suppliers/{id}", page).page("/suppliers/{id}/archivo", file)
}

/// Years of contracts that the page covers when nobody asks for more.
const YEARS: i32 = 5;
/// Patience for offers and partners, which take several questions.
const AROUND: Duration = Duration::from_secs(20);

#[derive(Debug, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Address {
    /// Calendar years back, counting this one.
    anios: Option<i32>,
    /// Contracts of one year only.
    anio: Option<i32>,
    /// Contracts with one entity only.
    entidad: Option<Str<1, 300>>,
    pagina: Option<usize>,
    formato: Option<Format>,
}
unchecked!(Address);

impl Address {
    fn period(&self) -> Period {
        Period::last(self.anios.unwrap_or(YEARS).clamp(1, 10))
    }

    /// `desde enero de 2022`
    fn since(&self) -> String {
        format!("desde {}", Month::of(self.period().from).long())
    }
}

/// Offers and partners, which need the accounts of the company.
struct Around {
    partners: Result<Partners>,
    bids: Result<Bids>,
}

/// What the sources say about one company beyond who it is.
struct Found {
    delivered: Result<Delivered>,
    around: Result<Around>,
    shops: Result<Shops>,
}

impl Found {
    async fn read(app: &Shared, nit: &str, period: Period) -> Self {
        let own = || (app.clone(), nit.to_owned());
        let ((a, k), (b, l), (c, m)) = (own(), own(), own());
        let (delivered, around, shops) = tokio::join!(
            within(MAIN, async move { read_delivered(&a, &k, period).await }),
            within(AROUND, async move { around(&b, &l).await }),
            within(EXTRA, async move { shops(&c, &m).await }),
        );
        Self { delivered, around, shops }
    }

    /// The name that contracts give, for a company that no directory describes.
    fn name(&self) -> Option<String> {
        let found = self.delivered.as_ref().ok()?;
        let elsewhere = found.elsewhere.iter().flat_map(|found| &found.contracts);
        let doubtful = found.doubtful.iter().map(|(_, contract)| contract);
        let every = found.contracts.iter().chain(doubtful).chain(elsewhere);
        every.map(|contract| contract.supplier.name.clone()).find(|name| !name.is_empty())
    }

    /// What could not be read, to say it once.
    fn missing(&self) -> Vec<(&'static str, &Error)> {
        let around = self.around.as_ref().ok();
        let elsewhere = self.delivered.as_ref().ok().map(|found| &found.elsewhere);
        [
            ("sus contratos en SECOP II", self.delivered.as_ref().err()),
            (
                "los contratos con su NIT en otras cuentas",
                elsewhere.and_then(|found| found.as_ref().err()),
            ),
            ("sus ofertas y sus grupos", self.around.as_ref().err()),
            (
                "los procesos en los que se presentó",
                around.and_then(|found| found.bids.as_ref().err()),
            ),
            (
                "los grupos de los que hace parte",
                around.and_then(|found| found.partners.as_ref().err()),
            ),
            ("sus establecimientos", self.shops.as_ref().err()),
        ]
        .into_iter()
        .filter_map(|(what, error)| Some((what, error?)))
        .collect()
    }

    fn evidence(&self) -> Vec<&Evidence> {
        let around = self.around.as_ref().ok();
        let mut out: Vec<&Evidence> = Vec::new();
        out.extend(self.delivered.iter().flat_map(|found| &found.procurement.evidence));
        out.extend(around.iter().flat_map(|found| found.bids.iter()).map(|found| &found.evidence));
        out.extend(
            around.iter().flat_map(|found| found.partners.iter()).map(|found| &found.evidence),
        );
        out.extend(self.shops.iter().map(|found| &found.evidence));
        out
    }
}

async fn around(app: &Shared, nit: &str) -> Result<Around> {
    let accounts = accounts(app, nit).await?;
    let partners = partners(app, nit, &accounts).await;
    let groups: Vec<String> = partners
        .iter()
        .flat_map(|found| &found.groups)
        .map(|group| group.code.clone())
        .filter(|code| !accounts.iter().any(|account| account.code == *code))
        .collect();
    let bids = bids(app, nit, &accounts, &groups).await;
    Ok(Around { partners, bids })
}

async fn page(
    caller: Caller,
    Path(id): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    let nit = known::nit_of(&caller.app, &id).await?;
    if id != nit {
        return Ok(redirect(format!("/suppliers/{nit}")));
    }
    let (described, found) = tokio::join!(
        describe(&caller.app, &nit),
        Found::read(&caller.app, &nit, address.period()),
    );
    let described = described?;
    let name = described.name().map(str::to_owned).or_else(|| found.name());
    let Some(name) = name else {
        return Ok(nothing(&caller, &nit, &described, &found)?.into_response());
    };
    if let Some(company) = described.companies.first() {
        caller.write(|tx| known::opened(tx, company, &name))?;
    }
    let delivered = found.delivered.as_ref();
    let mut page = Page::new(&name, Section::Suppliers)
        .crumb("/suppliers", "Proveedores")
        .actions(actions(&caller, &nit, &name, &described));
    let around = found.around.as_ref().ok();
    let bids = around.and_then(|around| around.bids.as_ref().ok());
    if let Ok(delivered) = delivered {
        page = page.lead(html! {
            (lead(delivered, &address))
            @if let Some(bids) = bids.filter(|found| !found.bids.is_empty()) {
                " " (related::result(bids, true))
            }
        });
    }
    let changes = delivered::changes(&caller.app, &found, &address).await;
    let read = changes.iter().flat_map(|changes| &changes.evidence);
    let evidence = described.evidence.iter().chain(found.evidence()).chain(read);
    let mut missing = about::unread_directories(&described);
    missing.extend(found.missing());
    let bids = bids.map(related::bids);
    let partners = around.and_then(|around| around.partners.as_ref().ok());
    let partners = partners.map(|found| related::partners(&nit, found));
    let body = html! {
        @if let Ok(delivered) = delivered { (figures(delivered)) }
        (about::identity(&nit, &described, delivered.ok()))
        div.split {
            div.stack {
                (unread_all(&missing))
                (about::signals(&described, delivered.ok()))
                @if let Ok(delivered) = delivered {
                    (delivered::section(&address, delivered, &changes))
                    (delivered::apart(delivered))
                }
                // Who forms a group matters more than where it made offers.
                @for part in if described.group() { [partners, bids] } else { [bids, partners] } {
                    @if let Some(part) = part { (part) }
                }
                @if let Ok(shops) = &found.shops { (related::shops(shops)) }
            }
            aside.stack { (about::directories(&described)) (about::limits(&address)) }
        }
    };
    Ok(sourced(page, caller.get(), evidence, body).into_response())
}

/// Its contracts and what changed in them, as a file.
async fn file(
    caller: Caller,
    Path(id): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("entity:read")?;
    let nit = known::nit_of(&caller.app, &id).await?;
    let (app, asked, period) = (caller.app.clone(), nit.clone(), address.period());
    let found = within(MAIN, async move { read_delivered(&app, &asked, period).await }).await?;
    let rows = delivered::asked(&found, &address);
    let ids: Vec<String> = rows.iter().map(|contract| contract.id.clone()).collect();
    let app = caller.app.clone();
    let after = within(EXTRA, async move { life::after(&app, ids).await }).await.ok();
    let name = rows.first().map_or(nit.as_str(), |contract| contract.supplier.name.as_str());
    let name = format!("contratos-de-{}", slug(name));
    let sheet = files::contracts(rows, after.as_ref());
    let read = found.procurement.evidence.iter();
    let read = read.chain(after.iter().flat_map(|after| after.evidence()));
    Ok(files::send(&caller, address.formato, &name, sheet, read)?)
}

fn actions(caller: &Caller, nit: &str, name: &str, known: &Described) -> Html {
    let candidate = known.companies.first().map(|company| company.candidate_id.as_str());
    html! {
        (ui::main_btn(&format!("/screening?empresa={nit}"), "Revisar en listas oficiales"))
        (follow(caller, &Topic { kind: "company", key: nit, title: name }))
        @if let Some(id) = candidate {
            (ui::btn(&format!("/suppliers?para={}&empresa={id}", Purpose::Compare), "Comparar con otras"))
            (ui::btn(&verify_href(id), "Abrir un caso de contraparte"))
        }
    }
}

/// What it sold to the State, in one paragraph that leads to the proof.
fn lead(found: &Delivered, address: &Address) -> Html {
    let since = address.since();
    if let Some(last) = found.contracts.first() {
        let contracts = fmt::count(found.total().contracts, "contrato", "contratos");
        let buyers = delivered::buyers(found).len() as u64;
        let when = last.signed.map(time::date).unwrap_or_default();
        return html! {
            "Firmó " a href="#contratos" { (contracts) } " con "
            (fmt::count(buyers, "entidad pública", "entidades públicas")) " " (since)
            ". El último es del " (when) ", con " (last.buyer.name) "."
        };
    }
    let doubtful =
        found.doubtful.len() + found.elsewhere.as_ref().map_or(0, |found| found.contracts.len());
    if doubtful > 0 {
        let count = fmt::count(doubtful as u64, "contrato público", "contratos públicos");
        return html! {
            "Hay " a href="#por-aclarar" { (count) } " que quizá "
            @if doubtful == 1 { "es suyo" } @else { "son suyos" }
            " y que Traza no le puede atribuir con seguridad."
        };
    }
    if found.procurement.registry.codes > 0 {
        return html! {
            "Está registrada como proveedora del Estado y no aparece ningún contrato suyo " (since) "."
        };
    }
    html! {
        "No aparece como proveedora del Estado en SECOP II, así que no se le conocen contratos públicos."
    }
}

fn figures(found: &Delivered) -> Html {
    let total = found.total();
    if total.contracts == 0 {
        return html! {};
    }
    let unpriced = match total.unpriced() {
        0 => "valor registrado".to_owned(),
        missing => format!(
            "valor registrado, sin contar {}",
            fmt::count(missing, "contrato que no lo trae", "contratos que no lo traen")
        ),
    };
    let buyers = delivered::buyers(found).len() as u64;
    let named = |count, one: &str, many: &str| (fmt::int(count), noun(count, one, many));
    let mut rows = vec![
        named(total.contracts, "contrato con el Estado", "contratos con el Estado"),
        (total.known().map_or_else(|| "Sin dato".into(), fmt::cop_short), unpriced),
        named(buyers, "entidad compradora", "entidades compradoras"),
    ];
    if let Some(day) = found.contracts.first().and_then(|contract| contract.signed) {
        rows.push((time::date(day), "último contrato".into()));
    }
    ui::figures(rows)
}

fn noun(count: u64, one: &str, many: &str) -> String {
    if count == 1 { one } else { many }.to_owned()
}

/// A number that no source knows, or that nobody could ask about.
fn nothing(caller: &Caller, nit: &str, known: &Described, found: &Found) -> Result<Page> {
    let number = format!("NIT {}", nit::display(nit));
    let evidence = known.evidence.iter().chain(found.evidence());
    let mut missing = about::unread_directories(known);
    missing.extend(found.missing());
    let then = known::name_then(caller, nit)?.filter(|_| !missing.is_empty());
    let (title_of_absence, absence) = if missing.is_empty() {
        (
            "Traza no encontró nada con ese NIT",
            "No aparece como sociedad en el registro mercantil, ni entre los proveedores del Estado, ni en las empresas más grandes, ni en contratos públicos. Las fundaciones y las cooperativas se registran de otra forma y Traza no las busca. Revisa que el número esté bien escrito.",
        )
    } else if then.is_some() {
        (
            "Ahora no se pueden mostrar sus datos",
            "Traza no pudo leer las fuentes que la describen. El nombre es el que tenía la última vez que la abriste.",
        )
    } else {
        (
            "Traza no sabe de quién es ese NIT",
            "No pudo preguntarles a todas las fuentes, así que no puede decir si existe.",
        )
    };
    let body = html! {
        (unread_all(&missing))
        (ui::empty(
            title_of_absence,
            absence,
            html! {
                (ui::small_btn("/suppliers", "Buscar por nombre"))
                (ui::small_btn(&format!("/screening?empresa={nit}"), "Revisar en listas oficiales"))
            },
        ))
        (about::left_out(known))
    };
    let page = Page::new(then.as_deref().unwrap_or(&number), Section::Suppliers);
    let page = page.crumb("/suppliers", "Proveedores");
    let page = if then.is_some() { page.lead(number) } else { page };
    Ok(sourced(page, caller.get(), evidence, body))
}

/// Buyer key of a contract, to keep only one.
fn same_buyer(contract: &crate::contracts::Contract, wanted: Option<&str>) -> bool {
    wanted.is_none_or(|wanted| key_of(contract) == wanted)
}
