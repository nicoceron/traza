//! Official publications that somebody found and that the map does not use yet. Each one says
//! what is missing before it can be a layer.

use traza_web::{Html, html};

/// Title, who published it and when, what it has and what is missing, and its links.
struct Publication {
    title: &'static str,
    about: &'static str,
    detail: &'static str,
    links: &'static [(&'static str, &'static str)],
}

/// Checked on 30 September 2026.
const NEWER: [Publication; 6] = [
    Publication {
        title: "Población por localidad y por UPL, proyección hasta 2035",
        about: "Secretaría Distrital de Planeación, publicada el 14 de mayo de 2025",
        detail: "El mapa ya usa la proyección por UPZ de esta misma publicación. Falta unir las \
                 tablas de las 20 localidades y las 33 UPL a sus límites.",
        links: &[(
            "Ver la publicación",
            "https://datosabiertos.bogota.gov.co/dataset/proyecciones-y-retroproyecciones-de-poblacion-2005-2035",
        )],
    },
    Publication {
        title: "Proyecciones de población por municipio, de 2018 a 2042",
        about: "DANE, edición del 8 de agosto de 2025",
        detail: "Población de 2026 por municipio, área, sexo y edad. Son estimaciones a partir del \
                 censo de 2018, no nuevos conteos por manzana.",
        links: &[(
            "Ver la publicación",
            "https://www.dane.gov.co/index.php/estadisticas-por-tema/demografia-y-poblacion/proyecciones-de-poblacion",
        )],
    },
    Publication {
        title: "Manzanas del Marco Geoestadístico Nacional 2025",
        about: "DANE, edición de 2025, con 44.374 manzanas en Bogotá",
        detail: "Trae el dibujo y los códigos más recientes, sin población. Falta comprobar cómo \
                 corresponden con los códigos de 2018.",
        links: &[(
            "Ver el servicio",
            "https://geoportal.dane.gov.co/mparcgis/rest/services/MGN2025/Serv_CapasMGN_2025/MapServer/215",
        )],
    },
    Publication {
        title: "Siniestros viales de Medellín",
        about: "Alcaldía de Medellín, de 2019 a 2025, con 235.820 registros",
        detail: "Puntos con fecha y gravedad. Falta confirmar las condiciones de uso, porque el \
                 servicio no las dice, y revisar qué significa cada campo.",
        links: &[(
            "Ver el servicio",
            "https://www.medellin.gov.co/servidormapas/rest/services/transporte/VM_Accidentes/MapServer/0",
        )],
    },
    Publication {
        title: "Estaciones de TransMilenio y paraderos del SITP",
        about: "TransMilenio, editada el 29 de septiembre de 2026, con 152 estaciones y 7.358 paraderos",
        detail: "Sirve para saber qué tan cerca queda el transporte. Falta confirmar la licencia, \
                 porque el servicio no la dice.",
        links: &[(
            "Ver el servicio",
            "https://gis.transmilenio.gov.co/arcgis/rest/services/Troncal/consulta_estaciones_troncales/FeatureServer/0",
        )],
    },
    Publication {
        title: "Cambio del área construida por manzana, de 2017 a 2026",
        about: "Catastro Bogotá, diez años",
        detail: "Permite comparar cuánto se construyó de un año a otro. Falta decidir cómo se \
                 comparan los años y cómo se muestran.",
        links: &[(
            "Ver el servicio",
            "https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/variacionareaconstruida/MapServer/1",
        )],
    },
];

/// Checked on 23 September 2026.
const ROADS: [Publication; 2] = [
    Publication {
        title: "Anuario de Siniestralidad Vial de Bogotá 2025",
        about: "Observatorio de Movilidad de Bogotá, enero a diciembre de 2025",
        detail: "Indicadores de seguridad vial y un libro de Excel con los datos. Falta revisar qué \
                 registros del libro se pueden ubicar en el mapa.",
        links: &[
            (
                "Abrir el anuario",
                "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-06/ANUARIO%20SINIESTRALIDAD%202025.pdf",
            ),
            (
                "Descargar el libro de Excel",
                "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-07/Base_Anuario_de_Siniestralidad_Vial_2025%20%282%29.xlsx",
            ),
            ("Ver la página", "https://observatorio.movilidadbogota.gov.co/publicaciones/anuarios"),
        ],
    },
    Publication {
        title: "Siniestros viales graves, primer semestre de 2026",
        about: "Observatorio de Movilidad de Bogotá, enero a junio de 2026",
        detail: "Una infografía con cifras de toda la ciudad. No trae la ubicación de cada siniestro.",
        links: &[
            (
                "Ver la infografía",
                "https://observatorio.movilidadbogota.gov.co/sites/default/files/2026-08/omb-Infografia-siniestros-graves-1er-semestre-2026.webp",
            ),
            (
                "Ver la página",
                "https://observatorio.movilidadbogota.gov.co/publicaciones/infografias/2026-sem-i-siniestralidad-vial",
            ),
        ],
    },
];

pub fn draw() -> Html {
    html! {
        section {
            h2 { "Publicaciones para contrastar los siniestros viales" }
            p {
                "Son cifras oficiales de toda la ciudad. El mapa usa los siniestros con ubicación, y "
                "estas publicaciones sirven para comprobar los totales. Los enlaces se revisaron el "
                "23 de septiembre de 2026."
            }
            (list(&ROADS))
        }
        section {
            h2 { "Fuentes por incorporar" }
            p {
                "Existen y serían útiles aquí, pero ninguna cifra del mapa sale de ellas todavía. Se "
                "revisaron el 30 de septiembre de 2026."
            }
            (list(&NEWER))
        }
    }
}

fn list(publications: &[Publication]) -> Html {
    html! {
        ul.items {
            @for publication in publications {
                li {
                    div {
                        h3 { (publication.title) }
                        p { (publication.detail) }
                        div.meta {
                            span { (publication.about) }
                            @for (name, address) in publication.links {
                                a href=(address) target="_blank" rel="noopener noreferrer" { (name) }
                            }
                        }
                    }
                }
            }
        }
    }
}
