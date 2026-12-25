//! What surrounds a company: the processes where it made an offer, the companies it joins with
//! and its shops.

use traza_kit::{fmt, text::excerpt, time};
use traza_web::{
    Html, html,
    ui::{self, Cell, Column, Line, cell},
};

use crate::{
    ciiu,
    companies::{
        bids::{Bid, Bids, Outcome},
        partners::{Group, Partners},
        shops::Shops,
    },
    names::sentence,
    ui::{
        announced::source_link,
        parts::{seller, step, worth},
    },
};

/// Offers shown before the rest are folded.
const FIRST: usize = 8;

pub fn bids(found: &Bids) -> Html {
    if found.bids.is_empty() && found.doubtful.is_empty() {
        return html! {};
    }
    let doubtful = found.doubtful.len() as u64;
    let (first, rest) = found.bids.split_at(found.bids.len().min(FIRST));
    html! {
        section id="ofertas" {
            h2 { "Procesos en los que se presentó" }
            @if !first.is_empty() {
                p { (result(found, false)) }
                (offers("Procesos en los que se presentó", first))
            }
            @if !rest.is_empty() {
                (ui::more(&fmt::count(rest.len() as u64, "proceso anterior", "procesos anteriores"), offers("Procesos anteriores", rest)))
            }
            @if doubtful > 0 {
                p {
                    (fmt::count(doubtful, "oferta salió", "ofertas salieron"))
                    " de una cuenta de SECOP II que también aparece con otro NIT, así que "
                    @if doubtful == 1 { "puede" } @else { "pueden" }
                    " ser de la otra empresa."
                }
                (ui::more("Ofertas de esa cuenta", offers("Ofertas de esa cuenta", &found.doubtful)))
            }
        }
    }
}

/// How it did, in one sentence that can lead to the offers.
pub fn result(found: &Bids, linked: bool) -> Html {
    let count = fmt::count(found.bids.len() as u64, "proceso", "procesos");
    let count = html! { @if linked { a href="#ofertas" { (count) } } @else { (count) } };
    let won = found.count(Outcome::Won) + found.count(Outcome::Together);
    html! {
        @if found.complete { "Se presentó a " (count) } @else { "De los " (count) " más recientes a los que se presentó" }
        @if won == 0 { @if found.complete { " y no aparece como ganadora." } @else { " no aparece como ganadora de ninguno." } }
        @else if found.complete { " y ganó " (fmt::int(won)) "." }
        @else { " ganó " (fmt::int(won)) "." }
    }
}

fn offers(label: &str, bids: &[Bid]) -> Html {
    let columns = [
        Column::new("Proceso"),
        Column::new("Entidad"),
        Column::fit("Publicado"),
        Column::new("Resultado"),
    ];
    html! { (ui::table(columns).label(label).rows(bids.iter().map(bid))) }
}

fn bid(bid: &Bid) -> Vec<Cell> {
    let line = match bid.outcome {
        Outcome::Won | Outcome::Together => Line::Rule,
        Outcome::Lost => Line::Literal,
        Outcome::Open | Outcome::Unknown => Line::Missing,
    };
    vec![
        cell(html! {
            (excerpt(&bid.name, 160))
            small { (source_link(bid.url.as_deref())) }
        }),
        cell(html! {
            @match &bid.account {
                Some(account) => a href={ "/customers/" (step(account)) } { (bid.buyer) },
                None => (bid.buyer),
            }
        }),
        cell(bid.published.map(time::date).unwrap_or_default()),
        cell(html! {
            (ui::line_with(line, bid.outcome.label()))
            @if let Some((name, nit)) = &bid.winner {
                small { a href={ "/suppliers/" (nit) } { (name) } }
            }
        }),
    ]
}

/// The consortiums and temporary unions of a company, or the companies that form it.
pub fn partners(nit: &str, found: &Partners) -> Html {
    if found.groups.is_empty() {
        return html! {};
    }
    let itself = found.groups.iter().all(|group| group.nit.as_deref() == Some(nit));
    let columns = [
        Column::new("Grupo"),
        Column::new("Quiénes lo forman"),
        Column::num("Contratos"),
        Column::num("Valor"),
    ];
    html! {
        section id="socios" {
            h2 { @if itself { "Quiénes la forman" } @else { "Con quién se ha unido" } }
            p.muted {
                @if itself { "Es una unión de empresas que contrata como una sola." }
                @else { "Estos contratos son del grupo y no se suman a los de la empresa." }
            }
            (ui::table(columns).label("Grupos de empresas").rows(found.groups.iter().map(|group| row(nit, group))))
            @if !found.complete { p.muted { "Hay más grupos. Estos son los más recientes." } }
        }
    }
}

fn row(nit: &str, group: &Group) -> Vec<Cell> {
    let kind = group.kind.as_deref().map(sentence);
    vec![
        cell(html! {
            @match &group.nit {
                Some(number) if number != nit => a href={ "/suppliers/" (number) } { (group.name) },
                _ => (group.name),
            }
            @if let Some(kind) = kind { small { (kind) } }
            @if let Some(day) = group.since { small { "Desde el " (time::date(day)) } }
        }),
        cell(html! {
            @for member in &group.members {
                div {
                    @if member.party.nit.as_deref() == Some(nit) { strong { (member.party.name) } }
                    @else { (seller(&member.party)) }
                    @if let Some(share) = member.share { ", " (fmt::dec(share, 0)) "\u{a0}%" }
                    @if member.leads { ", lidera" }
                }
            }
        }),
        cell(html! {
            @if group.total.contracts == 0 { span.muted { "Ninguno" } }
            @else {
                (fmt::int(group.total.contracts))
                @if let Some(day) = group.last { small { "El último, " (time::date(day)) } }
            }
        }),
        cell(html! { @if group.total.contracts > 0 { (worth(&group.total, false)) } }),
    ]
}

pub fn shops(found: &Shops) -> Html {
    if found.shops.is_empty() {
        return html! {};
    }
    let open = found.shops.iter().filter(|shop| shop.open).count() as u64;
    let columns = [
        Column::new("Establecimiento"),
        Column::new("Cámara de comercio"),
        Column::new("Estado"),
        Column::fit("Desde"),
    ];
    let rows = found.shops.iter().map(|shop| {
        let line = if shop.open { Line::Rule } else { Line::Review };
        let status = shop.status.as_deref().map(sentence);
        vec![
            cell(html! {
                (shop.name)
                @if let Some(name) = shop.activity.as_deref().and_then(ciiu::name) { small { (name) } }
            }),
            cell(shop.chamber.clone().unwrap_or_default()),
            cell(html! {
                (ui::line_with(line, status.as_deref().unwrap_or("Sin dato")))
                @if let Some(year) = shop.renewed { small { "Renovado en " (year) } }
            }),
            cell(shop.since.map(time::date).unwrap_or_default()),
        ]
    });
    html! {
        section {
            h2 { "Establecimientos" }
            p {
                "Tiene " (fmt::count(open, "establecimiento activo", "establecimientos activos"))
                " en el registro mercantil."
                @if !found.complete { " Hay más de los que se muestran." }
            }
            (ui::table(columns).label("Establecimientos").rows(rows))
        }
    }
}
