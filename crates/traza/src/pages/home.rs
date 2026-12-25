//! The first page: what waits for the person, where they left off and how to start something.

use std::sync::Arc;

use traza_cases::{
    Cases, WorkFilter,
    queue::{self, Waiting},
    ui::{href, words},
    work::Revision,
};
use traza_kit::{At, fmt, time};
use traza_web::{
    Caller, Html, Out, Page, Routes, html,
    ui::{self, Item, Section},
};

use super::{data::PERMISSION, front};
use crate::supply::{Supplier, Supply};

pub(super) fn routes() -> Routes {
    Routes::new().open("/", home)
}

/// A question people arrive with, where it is answered and what they get.
struct Start {
    href: &'static str,
    title: &'static str,
    gives: &'static str,
    permission: Option<&'static str>,
}

const fn start(href: &'static str, title: &'static str, gives: &'static str) -> Start {
    Start { href, title, gives, permission: None }
}

const STARTS: &[Start] = &[
    start(
        "/customers",
        "Encontrar a quién venderle",
        "Entidades públicas que compran lo que ofreces, con sus contratos y cuándo volverían a comprar.",
    ),
    start(
        "/suppliers",
        "Encontrar a quién comprarle",
        "Empresas que ya entregaron eso al Estado y lo que muestran sus contratos.",
    ),
    start(
        "/screening",
        "Revisar una empresa",
        "Su registro, sus contratos, sus multas y las listas donde aparece un nombre como el suyo.",
    ),
    start(
        "/markets",
        "Conocer un municipio",
        "Cuánta gente vive ahí, de qué vive, qué compra su alcaldía y cómo se compara con otros.",
    ),
    Start {
        permission: Some("investigation:read"),
        ..start(
            "/investigations",
            "Hacer una pregunta",
            "Escríbela con tus palabras y Traza la responde con las tablas que la contestan.",
        )
    },
    start(
        "/sources",
        "Buscar una fuente",
        "Todas las tablas y mapas que publica el Estado, con lo que significa cada columna.",
    ),
];

/// Work of the person who opens the page.
#[derive(Default)]
struct Mine {
    waiting: Waiting,
    recent: Vec<Revision>,
    /// News of what they follow, changes in the companies they watch and what is still running.
    pending: Option<Html>,
}

impl Mine {
    fn busy(&self) -> bool {
        self.waiting.cases > 0 || !self.recent.is_empty() || self.pending.is_some()
    }
}

async fn home(caller: Caller) -> Out<Page> {
    if caller.visits() {
        return front::page(&caller);
    }
    let mine = mine(&caller)?;
    let supply = caller.get::<Arc<Supplier>>().now();
    let page = match mine.waiting.cases {
        0 => Page::new("¿Qué quieres averiguar?", Section::Home),
        count => {
            let title = match count {
                1 => "Un caso te espera".to_owned(),
                count => format!("{} casos te esperan", fmt::int(count)),
            };
            Page::new(title, Section::Home)
                .lead(reasons(&mine.waiting))
                .actions(ui::main_btn("/review-queue", "Revisarlos"))
        }
    };
    Ok(page.body(html! {
        @if supply == Supply::Off && caller.can(PERMISSION) { (first()) }
        @if let Some(pending) = &mine.pending { (pending) }
        @if !mine.recent.is_empty() {
            section {
                div.row.between {
                    h2 { "Sigue donde ibas" }
                    a href="/cases" { "Todos los casos" }
                }
                (ui::items(mine.recent.iter().map(recent)))
            }
        }
        section {
            @if mine.busy() { h2 { "Empieza algo nuevo" } }
            ul.starts {
                @for start in STARTS.iter().filter(|start| start.permission.is_none_or(|needed| caller.can(needed))) {
                    li { a href=(start.href) { strong { (start.title) } span { (start.gives) } } }
                }
            }
        }
    }))
}

fn mine(caller: &Caller) -> traza_kit::Result<Mine> {
    let (cases, made) = (caller.get::<Cases>(), traza_work::made(caller));
    caller.read(|tx| {
        let pending = traza_work::pending(tx, cases, made)?;
        if !tx.can("case:read") {
            return Ok(Mine { pending, ..Mine::default() });
        }
        let recent = cases.revisions(tx, &WorkFilter::default(), None, 5)?.items;
        Ok(Mine { waiting: queue::waiting(tx)?, recent, pending })
    })
}

/// Why those cases wait, in one sentence for each reason.
fn reasons(waiting: &Waiting) -> String {
    [
        (
            waiting.evidence,
            "tiene evidencia que falta o venció",
            "tienen evidencia que falta o venció",
        ),
        (waiting.findings, "tiene una posible coincidencia", "tienen posibles coincidencias"),
        (waiting.expired, "tiene una decisión vencida", "tienen decisiones vencidas"),
    ]
    .into_iter()
    .filter(|(count, ..)| *count > 0)
    .map(|(count, one, many)| fmt::count(count, one, many))
    .chain((waiting.overdue > 0).then(|| {
        format!("Hay {}", fmt::count(waiting.overdue, "tarea atrasada", "tareas atrasadas"))
    }))
    .map(|sentence| format!("{sentence}."))
    .collect::<Vec<_>>()
    .join(" ")
}

fn recent(work: &Revision) -> Item {
    Item::new(href(&work.case_id, ""), work.title.as_str())
        .meta(words::status(work))
        .meta(work.kind.label())
        .aside(html! {
            span.muted title=(time::moment(work.updated_at)) {
                (time::relative(work.updated_at, At::now()))
            }
        })
}

/// Nothing can be answered until someone says where the data comes from.
fn first() -> Html {
    let choice = |supply: Supply, label: &str, main: bool| {
        html! {
            form method="post" action="/datos" {
                (ui::hidden("modo", supply.as_str()))
                (ui::hidden("inicio", "true"))
                button.btn.main[main] type="submit" { (label) }
            }
        }
    };
    html! {
        section.first {
            h2 { "Elige con qué datos empezar" }
            p {
                "En vivo, Traza le pregunta a la fuente oficial cada vez que abres algo, y lo que escribas viaja hasta ella. Con los ejemplos no sale nada de este computador, y las empresas son inventadas."
            }
            div.row {
                (choice(Supply::Live, "Consultar en vivo", true))
                (choice(Supply::Sample, "Ver con ejemplos", false))
            }
        }
    }
}
