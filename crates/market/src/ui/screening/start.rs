//! The question about a company or a person, and which lists can answer it here.

use traza_db::Key;
use traza_kit::{Result, fmt, time};
use traza_net::Net;
use traza_source::capability;
use traza_web::{
    Caller, Html, Page, html,
    ui::{self, Column, Section, cell},
};

use super::super::parts::{self, outside};
use crate::lists::{self, Copy, List, held, unread};

/// Official searches that only a person can do, with what they add.
const BY_HAND: [(&str, &str, &str); 4] = [
    (
        "Antecedentes disciplinarios, Procuraduría",
        "https://www.procuraduria.gov.co/pages/certificado-antecedentes.aspx",
        "Entrega un certificado con el número de documento o el NIT.",
    ),
    (
        "Boletín de responsables fiscales, Contraloría",
        "https://cfiscal.contraloria.gov.co/reportes/consultaboletinestrimestrales.aspx",
        "Trae el boletín vigente, que cambia cada tres meses.",
    ),
    (
        "Procesos judiciales, Rama Judicial",
        "https://consultaprocesos.ramajudicial.gov.co/Procesos/Index",
        "Busca demandas y procesos por nombre o número de radicado.",
    ),
    (
        "Registro mercantil, RUES",
        "https://www.rues.org.co/",
        "Dice si la empresa sigue registrada y quién la representa.",
    ),
];

/// Either field is enough for a company, so neither asks to be filled.
fn form(name: &str, number: &str) -> Html {
    html! {
        form.fields method="post" action="/screening" role="search" aria-label="Listas oficiales" {
            input type="hidden" name="_key" value=(Key::random().as_str());
            (ui::text("nombre", "Nombre o razón social").value(name).max(160).optional()
                .placeholder("Como aparece en su certificado"))
            (ui::text("numero", "NIT o cédula").value(number).max(40).optional()
                .hint("De una empresa basta con el NIT. De una persona escribe también el nombre."))
            (ui::submit("Revisar en las listas"))
        }
    }
}

/// The question, and what will be asked before asking it.
pub(super) fn start(caller: &Caller, name: &str, number: &str, problem: Html) -> Result<Page> {
    let held = held(&caller.app)?;
    let columns =
        [Column::new("Lista"), Column::new("Quién aparece en ella"), Column::new("Copia en Traza")];
    let rows = held.iter().map(|(list, copy)| {
        vec![
            cell(html! { (outside(list.page, list.name())) small { (list.publisher) } }),
            cell(list.about),
            cell(state(caller, list, copy.as_ref())),
        ]
    });
    let nothing = held.iter().all(|(list, copy)| copy.is_none() && closed(caller, list));
    Ok(Page::new("Revisar en listas oficiales", Section::Screening)
        .lead("Mira si una empresa o una persona aparece en listas de sanciones y multas antes de hacer negocios con ella.")
        .body(html! {
            (parts::on_pause(&caller.app, &[capability::SCREENING]))
            @if nothing { (switched_off()) }
            (problem)
            div.split {
                div.stack {
                    section { (form(name, number)) }
                    section {
                        h2 { "Listas oficiales" }
                        (ui::table(columns).label("Listas oficiales").rows(rows))
                    }
                }
                aside.stack {
                    section {
                        h2 { "Qué pasa con el nombre" }
                        p { "Traza copia las listas completas y compara aquí, así que el nombre no sale de esta instalación. Solo la lista de la Procuraduría se pregunta por persona." }
                        p { "La consulta no queda guardada. Para conservarla, abre un caso." }
                    }
                    (by_hand())
                }
            }
        }))
}

fn closed(caller: &Caller, list: &List) -> bool {
    lists::closed(&caller.app, list).is_some()
}

/// What this installation has of a list, or why it would not read it.
fn state(caller: &Caller, list: &List, copy: Option<&Copy>) -> Html {
    if let Some(copy) = copy {
        return html! {
            (fmt::count(copy.records, "registro", "registros"))
            small { "Leída el " (time::moment(copy.read_at)) }
        };
    }
    match lists::closed(&caller.app, list) {
        Some(why) => html! {
            "No se consulta"
            small { (unread(list.id, why.code(), why.message())) }
        },
        None if list.only_people() => html! { "Se pregunta por cada persona" },
        None => html! { "Se lee cuando la consultas" },
    }
}

/// Said when no list can be read and none is kept.
pub(super) fn switched_off() -> Html {
    parts::unread(&Net::off(), "las listas oficiales")
}

pub(super) fn by_hand() -> Html {
    html! {
        section {
            h2 { "Lo que debes consultar tú" }
            p.muted { "Estas páginas piden una verificación humana, así que Traza no las lee." }
            ul {
                @for (name, page, about) in BY_HAND { li { (outside(page, name)) ". " (about) } }
            }
        }
    }
}
