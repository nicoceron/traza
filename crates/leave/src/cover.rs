//! The page that somebody opens first in a copy: what it has, what it does not and why.

use std::collections::HashSet;

use maud::html;
use traza_cases::folder::VISIBLE;
use traza_db::Tx;
use traza_kit::{At, Error, Result, fmt, text::together, time};
use traza_web::{
    Keepsake, Listing, Page,
    ui::{self, Item, Section, Tone},
};

use crate::{LISTS, data::DATA};

/// A list of Traza that goes in a copy.
pub struct Part {
    pub path: &'static str,
    title: &'static str,
    about: &'static str,
    /// Where each thing of the list is. The part goes in the copy when there is one.
    under: &'static str,
}

const fn part(
    path: &'static str,
    title: &'static str,
    about: &'static str,
    under: &'static str,
) -> Part {
    Part { path, title, about, under }
}

const PARTS: &[Part] = &[
    part(
        "/cases",
        "Casos",
        "Su evidencia, sus documentos, su decisión y cada versión anterior.",
        "/cases/",
    ),
    part(
        "/investigations",
        "Investigaciones",
        "Las respuestas y los registros de donde salen.",
        "/investigations/",
    ),
    part(
        "/investigations/preguntas",
        "Preguntas al asistente",
        "Lo que respondió y con qué datos.",
        "/investigations/preguntas/",
    ),
    part(
        "/work/siguiendo",
        "Lo que sigue el equipo",
        "Entidades, contratos, empresas y búsquedas, con sus novedades.",
        "/work/siguiendo/",
    ),
    part(
        "/work/seguimientos",
        "Empresas vigiladas",
        "Cada cuánto se leían sus listas y qué decían.",
        "/work/seguimientos/",
    ),
    part(
        "/work/cambios",
        "Cambios encontrados",
        "Lo que una lista dijo distinto de una empresa y qué se decidió.",
        "/changes/",
    ),
    part(
        "/work/lotes",
        "Revisiones de varias empresas",
        "Las empresas de cada una y su resultado.",
        "/work/lotes/",
    ),
    part(
        "/work/portafolios",
        "Portafolios",
        "Quién respondía por cada empresa y cuándo tocaba mirarla.",
        "/work/portafolios/",
    ),
    part("/lists", "Listas propias", "Cada entrada, con sus cambios.", "/lists/"),
    part(
        "/identity",
        "Registros comparados",
        "Cuáles eran la misma empresa y quién lo decidió.",
        "/identity/",
    ),
    part(
        "/policies",
        "Políticas de verificación",
        "Lo que había que revisar antes de aprobar.",
        "/policies/",
    ),
    part(
        "/kyb-templates",
        "Formularios",
        "Lo que se les pedía a otras empresas.",
        "/kyb-templates/",
    ),
    part("/team", "Equipo", "Las personas del espacio y lo que podía hacer cada una.", ""),
];

/// The parts that have something, which is where the copy begins.
pub fn used(names: &[Keepsake]) -> Vec<&'static Part> {
    let of = |kept: &Keepsake| {
        let around = PARTS.iter().filter(|part| kept.address.starts_with(part.under));
        around.max_by_key(|part| part.under.len()).map(|part| part.path)
    };
    let used: HashSet<&str> = names.iter().filter_map(of).collect();
    PARTS.iter().filter(|part| part.under.is_empty() || used.contains(part.path)).collect()
}

/// Cases that nobody can open in Traza now, so they do not go in the copy.
pub fn hidden(tx: &Tx) -> Result<i64> {
    let sql =
        format!("SELECT count(*) FROM cases_case c WHERE c.tenant_id = ? AND NOT ({VISIBLE})");
    tx.count(&sql, [tx.tenant()?])
}

/// What the cover says of the rest.
pub struct Cover<'a> {
    pub workspace: &'a str,
    pub parts: &'a [&'static Part],
    pub lists: &'a [Listing],
    pub hidden: i64,
    /// Files that could not be read.
    pub missing: &'a [String],
}

impl Cover<'_> {
    pub fn page(&self) -> Page {
        let parts = self.parts.iter();
        let parts = parts.map(|part| Item::new(part.path, part.title).body(part.about));
        let count = |list: &Listing| fmt::count(list.rows.len() as i64, list.one, list.name);
        Page::new(format!("Copia de {}", self.workspace), Section::None)
            .lead(html! {
                "Todo lo que el espacio guardó en Traza hasta el " (time::moment(At::now()))
                ". Se abre en cualquier navegador, sin internet y sin Traza."
            })
            .body(html! {
                div.stack.sections {
                    section { h2.sr { "Contenido" } (ui::items(parts)) }
                    section {
                        h2 { "Para seguir trabajando con los datos" }
                        p {
                            a href=(LISTS) data-copy { "Listas.xlsx" }
                            " es una hoja de cálculo con " (fmt::count(self.lists.len() as i64, "lista", "listas"))
                            ". La carpeta " (DATA) " tiene lo mismo para un programa, con cada versión."
                        }
                        p { "Tiene " (together(&Vec::from_iter(self.lists.iter().map(count)), "y")) "." }
                    }
                    section {
                        h2 { "Lo que no está aquí" }
                        ul {
                            li { "Los datos públicos que alguien consultó y no guardó en un caso." }
                            li { "Los borradores que cada persona dejó sin terminar." }
                            li { "Las claves y las conexiones con otros sistemas." }
                            @if self.hidden > 0 {
                                li {
                                    (fmt::count(self.hidden, "caso oculto o vencido", "casos ocultos o vencidos"))
                                    ", que tampoco se " (if self.hidden == 1 { "puede" } else { "pueden" }) " abrir en Traza."
                                }
                            }
                        }
                        @if !self.missing.is_empty() {
                            (ui::note(Tone::Warn, "Archivos que no se pudieron leer", html! {
                                ul { @for name in self.missing { li { (name) } } }
                            }))
                        }
                    }
                }
            })
    }
}

/// What takes the place of a page that could not be read, so no link leads nowhere.
pub fn absent(error: &Error) -> Page {
    Page::new("Esta página no está en la copia", Section::None).lead(error.message().to_owned())
}
