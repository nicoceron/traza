//! Opens a new case.

use serde::Deserialize;
use traza_db::Tx;
use traza_kit::{Error, Identifier, List, Result, Str, Text, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options,
    ui::{self, Item, Section},
};

use super::words;
use crate::{
    Cases, api,
    drafts::forms::{Place, Selection, Unfinished},
    opportunity,
    work::{Content, CreateWork, Evidence, Kind, Offering, Scope, is_candidate},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/nuevo", choose)
        .form("/cases/nuevo", create)
        .form("/cases/{case}/empezar", begin)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    tipo: Option<Kind>,
    #[serde(default)]
    empresa: Vec<Identifier>,
    #[serde(default)]
    mercado: Str<0, 120>,
    #[serde(default)]
    familia: Str<0, 80>,
}
unchecked!(Wanted);

/// What a case can be about, and where each one begins.
fn kinds() -> Html {
    ui::items([
        Item::new("/customers", "Vender a una entidad pública")
            .body("Busca compras parecidas a lo que ofreces y guarda las que te interesan."),
        Item::new("/suppliers?para=comparar", "Comparar proveedores")
            .body("Elige entre dos y diez empresas y compara su evidencia y sus cotizaciones."),
        Item::new("/suppliers?para=verificar", "Verificar una contraparte")
            .body("Revisa una empresa contra listas oficiales y contra tu propia política."),
        Item::new("/cases/nuevo?tipo=market", "Entender un mercado")
            .body("Reúne lo que dicen las estadísticas públicas sobre un producto o una región."),
    ])
}

async fn choose(caller: Caller, Query(wanted): Query<Wanted>) -> Out<Page> {
    caller.require("case:create")?;
    let page = |title: &str| Page::new(title, Section::Cases).crumb("/cases", "Casos");
    let kind = match wanted.tipo {
        Some(Kind::Market) => Kind::Market,
        Some(kind @ (Kind::Shortlist | Kind::Relationship)) if !wanted.empresa.is_empty() => kind,
        _ => {
            return Ok(page("Abrir un caso")
                .lead("Empieza por lo que necesitas decidir.")
                .body(html! { h2.sr { "Qué puedes decidir" } (kinds()) }));
        }
    };
    let mut companies = Vec::new();
    if kind != Kind::Market {
        companies = caller.get::<Cases>().companies(&caller.app, &wanted.empresa).await?;
    }
    let from = Selection {
        kind,
        candidate_ids: wanted.empresa.clone(),
        opportunity_case_id: None,
        market_query: wanted.mercado.clone(),
        market_family: wanted.familia.clone(),
    };
    let left = caller.read(|tx| Unfinished::of(tx, Place::New(from)))?;
    let (title, lead, question) = match kind {
        Kind::Market => (
            "Entender un mercado",
            "Traza guarda lo que dicen hoy las estadísticas públicas para que la decisión tenga una fecha.",
            "¿Hay demanda suficiente de este producto en la región?",
        ),
        Kind::Shortlist => (
            "Comparar proveedores",
            "Las empresas entran como aparecen en la fuente. Confirmar quién es cada una es parte del caso.",
            "¿Qué proveedor cumple lo que necesitamos?",
        ),
        _ => (
            "Verificar una contraparte",
            "El caso reúne las verificaciones que pide tu política y quién las revisó.",
            "¿Podemos trabajar con esta empresa?",
        ),
    };
    Ok(page(title).lead(lead).body(html! {
        @if !companies.is_empty() { (chosen(&companies)) }
        (left.form("/cases/nuevo", "nuevo", "El caso que ibas a abrir", None, html! {
            (ui::hidden("tipo", kind))
            @for id in &wanted.empresa { (ui::hidden("empresa", id)) }
            (ui::text("titulo", "Título").max(200).value(suggested(kind, &companies)))
            (ui::text("pregunta", "Qué quieres decidir").placeholder(question).max(1000))
            @if kind == Kind::Market {
                (ui::text("mercado", "Producto o servicio").value(&wanted.mercado).max(120)
                    .hint("Una o dos palabras, como libros o mascotas. El caso guarda las cifras de encuestas del DANE que hablen de eso."))
                (ui::hidden("familia", &wanted.familia))
            }
            @if kind == Kind::Relationship {
                (ui::text("relacion", "Qué relación tendrán").placeholder("Proveedor, cliente, aliado…").max(300))
                (ui::text("actividad", "Para qué actividad").placeholder("Suministro de papelería para la sede").max(300))
            }
            @if kind == Kind::Shortlist {
                (ui::textarea("especificacion", "Qué necesitas comprar").max(5000)
                    .hint("Cantidad, medidas, normas o cualquier condición que deban cumplir."))
            }
            (ui::text("lugar", "Dónde").value("Colombia").max(300))
            (ui::radios("ofrece", "Se trata de", &options!(Offering), Offering::Goods.as_str()))
            (ui::submit("Abrir el caso"))
        }))
    }))
}

fn suggested(kind: Kind, companies: &[Evidence]) -> String {
    match (kind, companies) {
        (Kind::Relationship, [company]) => format!("Verificación de {}", company.title()),
        _ => String::new(),
    }
}

fn chosen(companies: &[Evidence]) -> Html {
    html! {
        section {
            h2 { @if companies.len() == 1 { "Empresa elegida" } @else { "Empresas elegidas" } }
            ul {
                @for company in companies {
                    li {
                        (company.title()) ", " (words::written_nit(company))
                        @if let Some(city) = company.text("city") { ", " (city) }
                    }
                }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewCase {
    tipo: Kind,
    titulo: Str<1, 200>,
    pregunta: Text,
    lugar: Str<1, 300>,
    ofrece: Offering,
    #[serde(default)]
    empresa: Vec<Identifier>,
    #[serde(default)]
    mercado: Str<0, 120>,
    #[serde(default)]
    familia: Str<0, 80>,
    #[serde(default)]
    relacion: Str<0, 300>,
    #[serde(default)]
    actividad: Str<0, 300>,
    #[serde(default)]
    especificacion: Str<0, 5000>,
}
unchecked!(NewCase);

async fn create(caller: Caller, Form(key, form): Form<NewCase>) -> Out<Response> {
    if form.empresa.iter().any(|id| !is_candidate(id)) {
        return Err(Error::validation(Some("empresa".into()), "CANDIDATE_INVALID").into());
    }
    let owner = crate::ident(&caller.viewer.principal)?;
    let mut scope = Scope::new(form.pregunta, form.lugar, time::today());
    scope.offering_kind = form.ofrece;
    scope.relationship = form.relacion;
    scope.activity = form.actividad;
    scope.specification = form.especificacion;
    let body = CreateWork {
        kind: form.tipo,
        title: form.titulo,
        content: Content::new(owner, scope),
        opportunity_case_id: None,
        candidate_ids: List::new(form.empresa).map_err(crate::full("empresas"))?,
        market_query: form.mercado,
        market_family: form.familia,
    };
    traza_kit::Check::check(&body)?;
    let work = api::start(&caller, &body, &key).await?;
    Ok(super::back(&work.case_id, "", "Caso abierto"))
}

/// What a person adds to saved purchases to start working on them.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Begin {
    pregunta: Text,
    especificacion: Str<1, 5000>,
    lugar: Str<1, 300>,
}
unchecked!(Begin);

/// What someone wrote before starting the analysis of saved purchases.
pub(super) fn begun(tx: &Tx, case: &str) -> Result<Unfinished> {
    let from = Selection {
        kind: Kind::Opportunity,
        candidate_ids: Vec::new(),
        opportunity_case_id: Some(crate::ident(case)?),
        market_query: Str::default(),
        market_family: Str::default(),
    };
    Unfinished::of(tx, Place::New(from))
}

/// The form that starts the analysis of saved purchases.
pub(super) fn begin_form(left: &Unfinished, case: &str, offer: &str, place: &str) -> Html {
    left.form(
        &super::href(case, "empezar"),
        "empezar",
        "El análisis que ibas a empezar",
        None,
        html! {
            (ui::text("pregunta", "Qué quieres decidir").max(1000)
                .placeholder("¿Presentamos oferta a estas entidades?"))
            (ui::textarea("especificacion", "Qué ofreces").value(offer).max(5000)
                .hint("Medidas, cantidades o normas. Con esto se compara lo que piden."))
            (ui::text("lugar", "Dónde").value(place).max(300))
            (ui::submit("Empezar el análisis"))
        },
    )
}

async fn begin(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Begin>,
) -> Out<Response> {
    let saved = caller.read(|tx| opportunity::of_case(tx, &case))?;
    let mut scope = Scope::new(form.pregunta, form.lugar, time::today());
    scope.offering_kind = saved.intent.offering_kind;
    scope.commercial_context = saved.intent.commercial_context.clone();
    scope.specification = Str::clip(&*form.especificacion);
    let body = CreateWork {
        kind: Kind::Opportunity,
        title: Str::clip(&*saved.intent.title),
        content: Content::new(crate::ident(&caller.viewer.principal)?, scope),
        opportunity_case_id: Some(crate::ident(&case)?),
        candidate_ids: List::default(),
        market_query: Str::default(),
        market_family: Str::default(),
    };
    api::start(&caller, &body, &key).await?;
    // The page changes completely, so it is read from the top.
    Ok(super::back(&case, "opportunity#contenido", "Análisis empezado"))
}
