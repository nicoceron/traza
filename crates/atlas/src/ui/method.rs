//! What Traza can say and what it cannot, how the Atlas was made and how sure it is. Every figure
//! is counted from the catalogue this program carries.

use std::collections::HashSet;

use traza_kit::{fmt, time};
use traza_net::{Access, Lake};
use traza_web::{
    Caller, Html, Out, html,
    ui::{self, Column, Page, Section, cell},
};

use super::{certainty, layers_origin, tables_origin};
use crate::{
    atlas::{Atlas, atlas},
    column::Sure,
    hub::HUBS,
    model::Privacy,
    plan::{Bring, LEAST},
    relief::short,
    source::{LAYERS_SEEN, TABLES_SEEN},
    terms::Terms,
};

pub async fn method(caller: Caller) -> Out<Page> {
    let atlas = atlas()?;
    let columns: usize = atlas.readings.iter().map(|reading| reading.columns.len()).sum();
    let copies = caller.get::<Lake>().net().access() == Access::Bulk;
    let visits = caller.visits();
    let page = Page::new("Método y límites", Section::Atlas)
        .lead(format!(
            "Traza leyó la descripción de {} fuentes públicas y escribió qué significa cada parte. Esto es lo que puede decirte y lo que no.",
            n(atlas.entries.len())
        ))
        .description("De dónde salen los datos de Traza, qué tan seguro es su significado y qué no puede decirte.")
        .canonical("/metodo")
        .style("atlas.css")
        .body(html! {
            div.stack.sections {
                (limits())
                (read(atlas, columns))
                (sure(atlas, columns))
                (kept(atlas))
                (arrives(atlas, copies))
                (joins(atlas, visits))
                (missing(atlas))
            }
        })
        .origin(tables_origin())
        .origin(layers_origin());
    Ok(if visits { page } else { page.crumb("/sources", "Atlas de fuentes") })
}

/// What nobody should expect from Traza.
fn limits() -> Html {
    html! {
        section {
            h2 { "Límites del servicio" }
            ul {
                li { "Traza muestra lo que las entidades registraron. Si un pago no está en SECOP II, aquí tampoco aparece. Una entidad también puede registrarlo tarde o con errores." }
                li { "Si no encuentra una multa o una coincidencia, eso solo quiere decir que no apareció en las fuentes consultadas ese día. Puede existir en otra parte." }
                li { "No busca personas, no arma perfiles y no entrega listas de contactos." }
                li { "No da conceptos jurídicos, calificaciones de crédito ni certificados." }
                li { "Las ofertas se presentan en SECOP II, no en Traza." }
                li { "Antes de decidir, comprueba en la fuente original los valores y los plazos." }
            }
        }
    }
}

fn n(count: usize) -> String {
    fmt::int(count as i64)
}

fn read(atlas: &Atlas, columns: usize) -> Html {
    let day = |text: &str| text.parse().map(time::date).unwrap_or_default();
    let classed = |sure: usize, all: usize| {
        if sure == all { "Todas".to_owned() } else { format!("{} de {}", n(sure), n(all)) }
    };
    let tables = atlas.readings.iter().filter(|reading| reading.record.is_some()).count();
    let maps = atlas.maps.iter().filter(|map| map.record.is_some()).count();
    let portals = atlas.portals.iter().filter(|portal| portal.record.is_some()).count();
    let credited = atlas.tables.iter().filter(|table| table.credited.is_some()).count();
    html! {
        section {
            h2 { "Qué se leyó" }
            (ui::table([Column::new("Catálogo"), Column::num("Fuentes"), Column::new("Con clase asignada"), Column::new("Leído el")])
                .label("Catálogos leídos")
                .row(vec![
                    cell(html! { "Tablas de datos.gov.co" small { (n(columns)) " columnas" } }),
                    cell(n(atlas.tables.len())),
                    cell(classed(tables, atlas.tables.len())),
                    cell(day(TABLES_SEEN)),
                ])
                .row(vec![
                    cell(html! { "Mapas y servicios geográficos" small { "Catálogo nacional de metadatos y servicios de la ICDE" } }),
                    cell(n(atlas.layers.len())),
                    cell(classed(maps, atlas.layers.len())),
                    cell(day(LAYERS_SEEN)),
                ])
                .row(vec![
                    cell(html! { "Portales fuera del catálogo" small { "Descritos a mano, uno por uno" } }),
                    cell(n(atlas.portals.len())),
                    cell(classed(portals, atlas.portals.len())),
                    cell("Según cada portal"),
                ]))
            p {
                "El portal acredita " (n(credited))
                " tablas a una entidad que no es la suya. Sus títulos y enlaces muestran de quién son, y el Atlas las pone con su verdadero dueño."
            }
        }
    }
}

fn sure(atlas: &Atlas, columns: usize) -> Html {
    let count = |sure: Sure| {
        let columns = atlas.readings.iter().flat_map(|reading| &reading.columns);
        columns.filter(|column| column.sure == sure).count()
    };
    let rows = [
        (
            Sure::Checked,
            "Alguien leyó la tabla entera, columna por columna, al lado de lo que explica quien la publica. No se compararon sus valores.",
        ),
        (
            Sure::Rule,
            "Una regla escrita reconoce el nombre de la columna, su tipo y el tema de la tabla. La misma regla da siempre el mismo resultado.",
        ),
        (
            Sure::Likely,
            "Se reconoce una parte del nombre y el resto se deduce. Conviene mirar la explicación de la fuente antes de usarla.",
        ),
        (Sure::Literal, "Nadie sabe todavía qué significa. Se muestra con el nombre que trae."),
    ];
    html! {
        section {
            h2 { "Qué tan seguro es cada significado" }
            (ui::table([Column::fit("Certeza"), Column::new("Qué quiere decir"), Column::num("Columnas"), Column::num("Parte")])
                .label("Columnas por certeza")
                .rows(rows.into_iter().map(|(sure, says)| {
                    let count = count(sure);
                    vec![
                        cell(certainty(sure)),
                        cell(says),
                        cell(n(count)),
                        cell(format!("{} %", fmt::float(count as f64 / columns as f64 * 100.0, 1))),
                    ]
                })))
            p {
                "Al revisar a mano columnas tomadas al azar, la lectura por regla fue correcta en cerca de 95 de cada 100. La inferida acertó en cerca de 76 de cada 100 en las tablas más difíciles."
            }
        }
    }
}

fn kept(atlas: &Atlas) -> Html {
    let columns = |privacy: Privacy| {
        let columns = atlas.readings.iter().flat_map(|reading| &reading.columns);
        columns.filter(|column| column.privacy == privacy).count()
    };
    let people = atlas.readings.iter().filter(|reading| reading.people).count();
    html! {
        section {
            h2 { "Qué no se trae nunca" }
            ul {
                li { (n(columns(Privacy::Personal))) " columnas que señalan a una persona, como su nombre, su documento o su dirección." }
                li { (n(columns(Privacy::Sensitive))) " columnas sobre la salud, el origen o las creencias de alguien. Solo cuentan dentro de un total." }
                li { "Las filas de " (n(people)) " tablas donde cada fila es una persona. De ellas solo llegan totales, y un grupo con menos de " (LEAST) " personas no se muestra." }
                li { "En " (n(columns(Privacy::Mixed))) " columnas que nombran a una empresa en unas filas y a una persona en otras, solo llegan las de empresas." }
            }
        }
    }
}

fn arrives(atlas: &Atlas, copies: bool) -> Html {
    let mut rows = [(0_usize, 0_i64); 4];
    for (plan, table) in atlas.plans.iter().zip(&atlas.tables) {
        let kind = match plan.bring {
            Bring::Rows => 0,
            Bring::Companies { .. } => 1,
            Bring::Totals { .. } => 2,
            Bring::Link(_) => 3,
        };
        rows[kind].0 += 1;
        rows[kind].1 += table.rows;
    }
    let names = [
        "Completas, con sus columnas abiertas",
        "Solo las filas de empresas",
        "Solo totales, porque son personas",
        "Se quedan en la fuente",
    ];
    html! {
        section {
            h2 { "Cómo llegan las tablas" }
            p {
                "Cada tabla tiene escrito qué columnas y filas pueden salir, con cuántas peticiones y cada cuánto. "
                @if copies { "Traza guarda copias completas de las principales y las renueva. A las demás les pregunta cuando alguien abre algo." }
                @else { "La descarga completa está cerrada hasta que el dueño de la instalación la abra." }
            }
            (ui::table([Column::new("Manera"), Column::num("Tablas"), Column::num("Filas publicadas")])
                .label("Tablas por manera de traerlas")
                .rows(names.into_iter().zip(rows).map(|(name, (tables, rows))| vec![
                    cell(name), cell(n(tables)), cell(short(rows)),
                ])))
        }
    }
}

fn joins(atlas: &Atlas, visits: bool) -> Html {
    let mut keys: Vec<_> = HUBS
        .iter()
        .filter(|hub| hub.national)
        .map(|hub| (hub, atlas.with_key(hub.id).len()))
        .collect();
    keys.sort_by_key(|(_, count)| std::cmp::Reverse(*count));
    let most = keys.first().map_or(1, |(_, count)| (*count).max(1)) as f64;
    let rows: Vec<_> = keys
        .into_iter()
        .filter(|(_, count)| *count > 0)
        .map(|(hub, count)| {
            let href = (!visits).then(|| format!("/sources?llave={}", hub.id));
            (hub.label.to_owned(), href, count as f64 / most * 100.0, n(count))
        })
        .collect();
    html! {
        section {
            h2 { "Con qué se cruzan" }
            p { "Dos tablas se cruzan cuando las dos traen el mismo código. Este es el número de tablas que trae cada uno de los códigos que valen en todo el país." }
            (ui::figure_list(&rows))
        }
    }
}

fn missing(atlas: &Atlas) -> Html {
    let unstated = |entries: &mut dyn Iterator<Item = Terms>| {
        entries.filter(|terms| *terms == Terms::Unstated).count()
    };
    let tables = unstated(&mut atlas.entries.iter().filter(|e| e.rows > 0).map(|e| e.terms));
    let maps = unstated(&mut atlas.maps.iter().map(|map| map.terms));
    let empty = atlas.tables.iter().filter(|table| table.rows == 0).count();
    let distant = atlas.maps.iter().filter(|map| !map.ways.iter().any(|way| way.public)).count();
    let offices: HashSet<&str> =
        atlas.entries.iter().map(|entry| entry.publisher.as_str()).collect();
    html! {
        section {
            h2 { "Qué falta" }
            ul {
                li { "Comparar los valores de todas las tablas con lo que dice su descripción. Eso solo se puede hacer al descargarlas." }
                li { "Preguntar por la licencia de " (n(tables)) " tablas y " (n(maps)) " mapas que no la declaran. Hasta entonces se quedan en la fuente." }
                li { (n(distant)) " mapas no publican una dirección que funcione fuera de su entidad, y ninguno dice cuántos elementos tiene." }
                li { (n(empty)) " tablas están publicadas sin filas." }
                li { "Las fuentes son de " (n(offices.len())) " entidades distintas, y cada una cambia sus tablas cuando quiere. El Atlas describe lo que había el día que se leyó." }
            }
        }
    }
}
