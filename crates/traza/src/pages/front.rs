//! The first page of a service that anybody can join, for whoever has not come in. It opens with
//! the days that real bodies take to pay, which is what people come to find out.

use traza_access::{
    plan::plans,
    ui::{BEGIN, prices},
};
use traza_atlas::atlas::atlas;
use traza_kit::fmt;
use traza_mail::mailer;
use traza_market::{parts::sourced, payments::board, roads, search_line};
use traza_web::{
    App, Caller, Html, Out, Page, html,
    ui::{self, Section},
};

const TITLE: &str = "Antes de ofertar, mira cuánto tarda la entidad en pagar";

pub(super) fn page(caller: &Caller) -> Out<Page> {
    let (_, days) = plans().trial();
    let page = Page::new(TITLE, Section::Home)
        .no_heading()
        .canonical("/")
        .description("Traza reúne lo que el Estado colombiano publica sobre cada entidad, contrato y municipio. Busca una entidad y mira cuántos días tarda en pagar.");
    let board = board(&caller.app).ok().flatten();
    let drawn = board.as_deref().and_then(roads);
    let body = html! {
        section.hero {
            h1 tabindex="-1" { (TITLE) }
            p.lead { "Traza reúne lo que el Estado publica sobre cada entidad, contrato y municipio. Cada dato lleva su fuente y su fecha." }
            (search_line(""))
            div.row {
                (ui::btn(BEGIN, &format!("Probar {days} días")))
                "No pedimos tarjeta."
            }
        }
        @if let Some(drawn) = &drawn { (strip(drawn)) }
        section { h2 { "Qué puedes hacer" } (uses(&caller.app)) }
        section { h2 { "Para quién" } (people()) }
        (sources()?)
        (cost())
    };
    Ok(match board.filter(|_| drawn.is_some()) {
        Some(board) => sourced(page, caller.get(), &board.evidence, body),
        None => page.body(body),
    })
}

/// The days of some bodies on one scale, from one edge of the window to the other.
fn strip(roads: &Html) -> Html {
    html! {
        section.strip {
            div {
                h2 { "Días desde que reciben una factura hasta que la pagan" }
                (roads)
                p {
                    "Son las que más facturas pagaron en los últimos 12 meses, según las fechas que ellas mismas registraron en SECOP II. "
                    a href="/entidades" { "Buscar otra entidad" }
                }
            }
        }
    }
}

fn uses(app: &App) -> Html {
    let told = if mailer(app).is_some() {
        "Te escribimos el día en que algo cambie."
    } else {
        "Traza te muestra qué cambió y desde cuándo."
    };
    let all = [
        (
            "Conocer a la entidad",
            "Mira qué compra, cuántas ofertas recibe y cada cuánto adiciona o suspende contratos. Mira también cuántos días pasan desde que recibe una factura hasta que la paga. Así decides si te presentas y calculas cuánto te cuesta esperar.",
        ),
        (
            "Seguir un contrato",
            "Revisa en una sola página sus adiciones, suspensiones, garantías, facturas y pagos.",
        ),
        (
            "Encontrar dónde ofertar",
            "Busca lo que vendes en los planes de compra y en los procesos abiertos. Mira quién lo vendió antes y por cuánto.",
        ),
        (
            "Comparar una empresa con listas",
            "Busca su nombre o su NIT en la lista OFAC, en las multas registradas en SECOP y en tus propias listas. Si hay una coincidencia, ves por qué puede ser la misma empresa y por qué puede no serlo.",
        ),
        (
            "Decidir en equipo",
            "Abre un caso, guarda la evidencia con su fecha y deja escrito quién decidió y por qué.",
        ),
    ];
    html! {
        div.cols.uses {
            @for (title, text) in all { div { h3 { (title) } p { (text) } } }
            div {
                h3 { "Enterarte de los cambios" }
                p { "Elige las entidades y los contratos que te importan. " (told) }
            }
        }
    }
}

fn people() -> Html {
    let all = [
        (
            "Empresas que le venden al Estado",
            "Para elegir dónde ofertar y seguir lo que ya contrataron.",
        ),
        (
            "Consultoras y firmas de abogados",
            "Para trabajar las ofertas de varios clientes con la fuente a la mano.",
        ),
        ("Interventores y supervisores", "Para revisar qué quedó registrado en cada contrato."),
    ];
    html! { dl.people { @for (who, why) in all { div { dt { (who) } dd { (why) } } } } }
}

fn sources() -> traza_kit::Result<Html> {
    let count = atlas()?.entries.len();
    Ok(html! {
        section {
            h2 { "De dónde salen los datos" }
            p {
                "De SECOP II y de las tablas que las entidades publican en el portal de datos abiertos del Estado. Junto a cada cifra ves qué tabla la trae, quién la publica y de qué fecha es. Si una fuente no respondió, te lo decimos."
            }
            p {
                "Traza tiene descritas " (fmt::int(count as u64)) " fuentes públicas del país, y dice qué tan segura está de cada una. "
                a href="/metodo" { "Cómo se hizo y qué no puede decirte" }
            }
            p { "Traza es un servicio privado. Ninguna entidad del Estado lo respalda." }
        }
    })
}

fn cost() -> Html {
    let (trial, days) = plans().trial();
    html! {
        section {
            h2 { "Un precio por empresa" }
            p { "No cobramos por usuario. Pruebas el plan " (trial.name) " " (days) " días sin dar una tarjeta, y al terminar no se cobra nada." }
            (prices())
            div.row {
                (ui::main_btn(BEGIN, &format!("Probar {days} días")))
                (ui::btn("/planes", "Ver qué trae cada plan"))
            }
        }
    }
}
