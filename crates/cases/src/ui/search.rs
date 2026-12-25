//! The page of the search box, and the list it opens while someone types.
//!
//! Both only look through what this installation stores, so they answer at once and no source
//! learns what was written. The page then offers the parts of Traza that do ask the sources.

use serde::Deserialize;
use traza_kit::{
    At, Result, Str, fmt,
    text::{excerpt, words},
    time, unchecked,
};
use traza_web::{
    Caller, Finder, Hit, Hits, Html, Out, Page, Query, Routes, html,
    ui::{self, Item, Section, Tone},
};
use url::form_urlencoded::Serializer;

use super::href;
use crate::{
    library::{self, LibraryFilters, LibraryItem},
    search::speaks_of,
};

/// Results of each slice on the page, and in the list that opens while someone types.
const EACH: usize = 6;
const TYPING: usize = 5;
/// Letters that a search needs.
const LEAST: usize = 2;

pub(super) fn routes() -> Routes {
    Routes::new().page("/search", page).page("/search/opciones", typing)
}

/// A page that someone may look for by what it is about.
struct Place {
    title: &'static str,
    detail: &'static str,
    href: &'static str,
    permission: &'static str,
    words: &'static str,
    /// The part of its address that takes a text to look for.
    asks: Option<&'static str>,
}

impl Place {
    const fn asking(mut self, name: &'static str) -> Self {
        self.asks = Some(name);
        self
    }

    fn address(&self, text: &str) -> String {
        match self.asks {
            Some(name) if !text.is_empty() => address(self.href, name, text),
            _ => self.href.to_owned(),
        }
    }
}

const fn place(
    title: &'static str,
    detail: &'static str,
    href: &'static str,
    permission: &'static str,
    words: &'static str,
) -> Place {
    Place { title, detail, href, permission, words, asks: None }
}

const PLACES: [Place; 22] = [
    place(
        "Compradores",
        "Entidades públicas que compran lo que vendes",
        "/customers",
        "entity:read",
        "clientes entidades licitaciones contratos procesos planes secop vender oportunidades",
    )
    .asking("q"),
    place(
        "Cuánto tardan en pagar las entidades",
        "Los días que esperan sus facturas, una entidad al lado de otra",
        "/customers/pagos",
        "entity:read",
        "pagos facturas demora mora cartera cobrar dias plazo comparar compradores",
    )
    .asking("q"),
    place(
        "Proveedores",
        "Empresas por nombre, NIT, producto o actividad",
        "/suppliers",
        "entity:read",
        "empresas nit razon social comprar cotizar directorio",
    )
    .asking("q"),
    place(
        "Verificar",
        "Sanciones y multas de una empresa o una persona",
        "/screening",
        "entity:read",
        "verificaciones sanciones multas listas ofac onu antecedentes riesgo debida diligencia",
    )
    .asking("q"),
    place(
        "Casos",
        "Lo que tu equipo está decidiendo, con más filtros",
        "/cases",
        "case:read",
        "expedientes carpetas decisiones",
    )
    .asking("q"),
    place(
        "Territorio",
        "Quién vive en un departamento o municipio y de qué vive",
        "/markets",
        "geography:read",
        "departamentos municipios poblacion economia mercados empleo dane hogares consumo encuestas",
    )
    .asking("q"),
    place(
        "Dinero público",
        "En qué gastan los municipios y los departamentos, y con quién contratan",
        "/markets/dinero",
        "geography:read",
        "presupuesto gasto gastos inversion alcaldia alcaldias gobernacion contraloria cuipo proyectos pagos recursos",
    )
    .asking("q"),
    place(
        "Mapa",
        "Calles, edificios y lugares de una ciudad",
        "/geo",
        "geography:read",
        "ciudades barrios manzanas direcciones estratos",
    )
    .asking("buscar"),
    place(
        "Atlas de fuentes",
        "Las tablas y los mapas que publica el Estado",
        "/sources",
        "catalog:read",
        "datos abiertos tablas conjuntos publicaciones",
    )
    .asking("q"),
    place(
        "Investigaciones",
        "Preguntas que necesitan varias fuentes",
        "/investigations",
        "investigation:read",
        "preguntas analisis",
    )
    .asking("q"),
    place(
        "Abrir un caso",
        "Guarda una pregunta, su evidencia y lo que decidas",
        "/cases/nuevo",
        "case:create",
        "crear nuevos oportunidad contraparte proveedores mercado",
    ),
    place(
        "Por revisar",
        "Lo que espera una decisión, una tarea o una evidencia",
        "/review-queue",
        "case:read",
        "revisiones pendientes cola decisiones tareas vencidas aprobar aprobaciones",
    ),
    place(
        "Textos sin guardar",
        "Lo que dejaste a medio escribir",
        "/drafts",
        "case:read",
        "borradores recuperar formularios",
    ),
    place(
        "Políticas de verificación",
        "Qué se revisa antes de aprobar a una empresa",
        "/policies",
        "case:read",
        "reglas requisitos cumplimiento",
    ),
    place(
        "Identidad de empresas",
        "Registros que pueden ser de la misma empresa",
        "/identity",
        "case:read",
        "duplicadas repetidas misma",
    ),
    place(
        "Conservación",
        "Quién puede abrir cada caso y hasta cuándo",
        "/lifecycle",
        "case:lifecycle",
        "borrar retencion restringir restringidos cuarentena cerrar espacio",
    ),
    place(
        "Seguimiento",
        "Empresas vigiladas, lo que cambió en ellas y revisiones de muchas a la vez",
        "/work",
        "case:read",
        "vigilar vigilancia avisos alertas cambios programar repetir lote lotes masivo portafolio trabajo recurrente",
    ),
    place(
        "Escenarios",
        "Cuentas con los supuestos que elijas",
        "/scenarios",
        "case:read",
        "calcular costos estimar proyecciones",
    ),
    place(
        "Listas propias",
        "Tus listas de clientes, proveedores o personas",
        "/lists",
        "private_list:screen",
        "privadas clientes proveedores bloqueados",
    ),
    place(
        "Equipo",
        "Las personas del espacio y lo que puede hacer cada una",
        "/team",
        "search:read",
        "personas usuarios roles permisos invitar invitaciones",
    ),
    place(
        "Integraciones",
        "Claves para otros programas y avisos automáticos",
        "/integrations",
        "service_account:manage",
        "api webhook webhooks token conectar notificar",
    ),
    place(
        "Ajustes",
        "Tu cuenta y el espacio de trabajo",
        "/ajustes",
        "search:read",
        "configuracion preferencias cuenta",
    ),
];

fn address(path: &str, name: &str, text: &str) -> String {
    let query = Serializer::new(String::new()).append_pair(name, text).finish();
    format!("{path}?{query}")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    q: Str<0, 120>,
}
unchecked!(Asked);

/// Signs and spaces are not enough to look for something.
fn enough(text: &str) -> bool {
    words(text).iter().map(String::len).sum::<usize>() >= LEAST
}

/// What every slice finds, after the pages of Traza that speak about the text.
async fn find(caller: &Caller, text: &str, each: usize) -> Hits {
    let mut hits = caller.search(caller, text, each).await;
    let places = PLACES.iter().filter(|place| {
        caller.can(place.permission) && speaks_of(&format!("{} {}", place.title, place.words), text)
    });
    let places = places.take(each).map(|place| Hit {
        group: "Ir a",
        title: place.title.into(),
        detail: place.detail.into(),
        href: place.href.into(),
    });
    hits.all.splice(0..0, places);
    hits
}

/// Results under their headings, in the order they came.
fn grouped(hits: &[Hit]) -> Vec<(&'static str, Vec<&Hit>)> {
    let mut groups: Vec<(&str, Vec<&Hit>)> = Vec::new();
    for hit in hits {
        match groups.iter_mut().find(|(name, _)| *name == hit.group) {
            Some((_, group)) => group.push(hit),
            None => groups.push((hit.group, vec![hit])),
        }
    }
    groups
}

async fn page(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    caller.require("search:read")?;
    let text = asked.q.as_str();
    let found = if enough(text) { Some(find(&caller, text, EACH).await) } else { None };
    let form = html! {
        div.field {
            label for="buscar" { "Qué buscas" }
            div.search {
                input type="search" id="buscar" name="q" value=(text) maxlength="120"
                    placeholder="Título, empresa, NIT, lugar o fuente" autocomplete="off"
                    autofocus[text.is_empty()];
                button.btn.main type="submit" { "Buscar" }
            }
        }
    };
    Ok(Page::new("Buscar en Traza", Section::None).body(html! {
        (ui::swap_form("/search", "#resultados", form))
        @if text.is_empty() {
            section id="resultados" {
                h2 { "Empieza por una de estas partes" }
                (parts(&caller, text))
            }
        } @else {
            div id="resultados" .split {
                div.stack {
                    @match &found {
                        Some(hits) => (results(text, hits)),
                        None => (ui::note(Tone::Info, "", "Escribe al menos dos letras o números.")),
                    }
                }
                aside { section {
                    h2 { "Buscar «" (excerpt(text, 60)) "» en" }
                    @if caller.can("entity:read") {
                        p.muted { "Compradores, Proveedores y Verificar se lo preguntan a las fuentes públicas." }
                    }
                    (parts(&caller, text))
                } }
            }
        }
    }))
}

fn results(text: &str, hits: &Hits) -> Html {
    let again = address("/search", "q", text);
    html! {
        @if hits.partial {
            (ui::note(Tone::Warn, "", html! {
                "Una parte de Traza no respondió, así que puede haber más resultados. "
                a href=(again) { "Buscar de nuevo" }
            }))
        }
        @if hits.all.is_empty() {
            (ui::empty(
                &format!("Nada con «{}»{}", excerpt(text, 60), if hits.partial { " en lo que respondió" } else { "" }),
                html! {
                    "Traza buscó en lo que tiene guardado aquí, el " (time::moment(At::now()))
                    ". Eso no quiere decir que no exista. Prueba con menos palabras o búscalo en otra parte de Traza."
                },
                html! {},
            ))
        } @else {
            p.sr data-say { (total(hits)) }
            p.muted { "Traza buscó en lo que tiene guardado aquí, el " (time::moment(At::now())) "." }
            @for (group, hits) in grouped(&hits.all) {
                section {
                    h2 { (group) }
                    (ui::items(hits.iter().map(|hit| {
                        let item = Item::new(&hit.href, &hit.title);
                        if hit.detail.is_empty() { item } else { item.meta(&hit.detail) }
                    })))
                }
            }
        }
    }
}

fn total(hits: &Hits) -> String {
    fmt::count(hits.all.len() as i64, "resultado", "resultados")
}

/// The parts of Traza that can look for the same text in their own way.
fn parts(caller: &Caller, text: &str) -> Html {
    let parts = PLACES.iter().filter(|place| place.asks.is_some() && caller.can(place.permission));
    ui::items(parts.map(|part| Item::new(part.address(text), part.title).meta(part.detail)))
}

/// What the box shows under it while someone types. The script says the first line aloud.
async fn typing(caller: Caller, Query(asked): Query<Asked>) -> Out<Html> {
    caller.require("search:read")?;
    let text = asked.q.as_str();
    if !enough(text) {
        return Ok(html! { p { "Escribe al menos dos letras o números." } });
    }
    let hits = find(&caller, text, TYPING).await;
    let mut number = 0..;
    Ok(html! {
        @if hits.all.is_empty() {
            p {
                @if hits.partial { "Una parte de Traza no respondió. En el resto no hay nada con ese texto." }
                @else { "Nada con ese texto en lo que Traza tiene guardado aquí." }
            }
        } @else {
            p.sr { (total(&hits)) }
            div id="sugerencias" role="listbox" aria-label="Resultados" {
                @for (group, hits) in grouped(&hits.all) {
                    div role="group" aria-label=(group) {
                        span aria-hidden="true" { (group) }
                        @for hit in hits {
                            a role="option" id=(format!("sugerencia-{}", number.next().unwrap_or(0)))
                                href=(hit.href) tabindex="-1" aria-selected="false" {
                                (hit.title) " " small { (hit.detail) }
                            }
                        }
                    }
                }
            }
        }
        @if hits.partial && !hits.all.is_empty() { p { "Una parte de Traza no respondió. Puede haber más." } }
        a.all href=(address("/search", "q", text)) {
            @if hits.all.is_empty() { "Buscar en otra parte" } @else { "Ver todos los resultados" }
        }
    })
}

/// Finds cases for the search box: only the ones that the person may open.
pub(crate) struct Shelved;

impl Finder for Shelved {
    fn find(&self, caller: &Caller, text: &str, limit: usize) -> Result<Vec<Hit>> {
        if !caller.can("case:read") || caller.viewer.tenant.is_none() {
            return Ok(Vec::new());
        }
        let filters = LibraryFilters { query: Str::clip(text), ..LibraryFilters::default() };
        let page = caller.read(|tx| library::list(tx, caller.get(), &filters, None, limit))?;
        let mut hits: Vec<Hit> = page.items.iter().map(described).collect();
        // The last place says how many there are and leads to all of them.
        if page.total > limit as i64 {
            hits.truncate(limit.saturating_sub(1));
            hits.push(Hit {
                group: "Casos",
                title: format!("Ver los {} casos con este texto", fmt::int(page.total)),
                detail: "Con filtros por estado, persona y fecha".into(),
                href: address("/cases", "q", text),
            });
        }
        Ok(hits)
    }
}

/// A case with what tells it from another with a similar title.
fn described(item: &LibraryItem) -> Hit {
    let mut detail = format!("{}, {}", item.kind.label(), item.state.label().to_lowercase());
    if !item.subjects.is_empty() {
        detail = format!("{detail}. {}", item.subjects.join(", "));
    }
    Hit { group: "Casos", title: item.title.clone(), detail, href: href(&item.case_id, "") }
}
