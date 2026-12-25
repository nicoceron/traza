//! One portal of the State that keeps its data outside the national catalogue.

use traza_web::{
    html,
    ui::{self, Origin, Page, Section, Tone},
};

use super::{layer::kin, outside};
use crate::{
    atlas::{Atlas, Entry},
    portal::Access,
};

pub fn page(atlas: &Atlas, entry: &Entry, at: usize) -> Page {
    let portal = &atlas.portals[at];
    let how = match portal.access {
        Access::Api => "Un programa puede pedirle los datos con una dirección fija.",
        Access::File => "Publica archivos completos para descargar.",
        Access::Map => "Un programa puede pedirle los elementos de sus mapas.",
        Access::Query => {
            "Responde una pregunta a la vez y en su página. No entrega la lista completa."
        }
        Access::Board => "Muestra gráficas y no ofrece un archivo con los datos.",
        Access::Paper => "Publica documentos que alguien tiene que leer.",
        Access::List => "Es una lista que lleva a otras fuentes.",
        Access::Closed => "Pide un control o un permiso antes de responder. Traza no lo salta.",
    };
    let closed = matches!(portal.access, Access::Closed | Access::Query | Access::Board);
    let mut page = Page::new(entry.title.clone(), Section::Atlas)
        .crumb("/sources", "Atlas de fuentes")
        .lead(html! { (portal.about) })
        .actions(outside(portal.page, "Abrir el portal", "btn"))
        .style("atlas.css")
        .body(html! {
            div.split {
                div.stack.sections {
                    section {
                        h2 { "Cómo entrega los datos" }
                        @if closed {
                            (ui::note(Tone::Warn, portal.access.label(), html! { p { (how) } }))
                        } @else {
                            p { b { (portal.access.label()) } ". " (how) }
                        }
                        @if let Some(direct) = portal.direct {
                            div.row {
                                (outside(direct, "Ir directo a los datos", "btn small"))
                                (ui::copy(direct, "Copiar dirección"))
                            }
                        }
                    }
                    (kin(atlas, entry))
                }
                aside.stack {
                    h2 { "Ficha" }
                    (ui::facts_lines([
                        ("Publica", html! { (portal.office) }),
                        ("Licencia", html! { (entry.terms.label()) small { (entry.terms.in_a_paid_product()) } }),
                        ("Clase", html! {
                            @match entry.record {
                                Some(record) => a href=(format!("/sources/clase/{}", record.id)) { (record.label) },
                                None => "Reúne varias",
                            }
                        }),
                    ]))
                }
            }
        })
        .origin(
            Origin::new("Lista de portales públicos de Traza")
                .note("Descrita a mano a partir de la página de cada portal. No se ha descargado ningún dato"),
        );
    if let Some(record) = entry.record {
        page = page.crumb(format!("/sources?tema={}", record.topic.id), record.topic.label);
    }
    page
}
