//! What each plan costs and includes, side by side, and the page where anyone can read it.

use serde::Deserialize;
use traza_kit::{fmt, unchecked};
use traza_web::{
    Html, Out, Page, Query, Response, Routes, Shared,
    axum::{extract::State, response::IntoResponse},
    html,
    ui::{self, Column, Mark, Section, cell},
    viewer,
};

use super::{
    questions::{custom, free, questions},
    to_provider,
};
use crate::{
    billing::Billing,
    plan::{Every, Measure, Plan, Product, plans},
};

pub(super) fn routes() -> Routes {
    Routes::new().page("/planes", show)
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    interval: Every,
}
unchecked!(Asked);

/// The offer of the service, for someone who has not come in.
async fn show(State(app): State<Shared>, Query(asked): Query<Asked>) -> Out<Response> {
    if app.find::<Billing>().is_none() || viewer().is_some() {
        return Ok(traza_web::redirect("/suscripcion"));
    }
    let (trial, days) = plans().trial();
    let begin = |plan: &'static Plan| {
        let label = format!("Probar {days} días");
        if plan.id == trial.id {
            ui::main_btn("/entrar?crear=1", &label)
        } else {
            html! {}
        }
    };
    let page = Page::new("Un precio por empresa", Section::None)
        .canonical("/planes")
        .description("Cuánto cuesta Traza al mes y al año, qué incluye cada plan y qué puedes ver gratis.")
        .lead(format!(
            "No cobramos por usuario. {} cubre hasta {}. El año cuesta lo mismo que diez meses.",
            trial.name,
            fmt::count(trial.most(Measure::People), "persona", "personas"),
        ))
        .body(html! {
            section {
                h2.sr { "Planes" }
                (rhythm(asked.interval))
                (columns(asked.interval, None, begin))
                p { "Pruebas " (trial.name) " " (days) " días sin dar una tarjeta. Después eliges un plan, o sigues leyendo lo que guardaste." }
            }
            div.cols { (free(&app)) (custom(&app)) }
            section { h2 { "Qué trae cada uno" } (comparison()) }
            section { h2 { "Preguntas frecuentes" } (questions(&app)) }
        });
    Ok(to_provider(&app, page.into_response()))
}

/// What each plan costs by the month, for the first page of the service.
pub fn prices() -> Html {
    columns(Every::Month, None, |_| html! {})
}

/// Chooses between paying by the month and by the year.
pub(super) fn rhythm(every: Every) -> Html {
    let year = Some(Every::Year.as_str());
    let current = (every == Every::Year).then_some(Every::Year.as_str());
    ui::chips("interval", current, &[(None, "Por mes".into()), (year, "Por año".into())])
}

/// `US$ 99`, or also in pesos when there is someone to send the invoice.
pub(super) fn price(plan: &Plan, every: Every) -> String {
    let dollars = dollars(plan.usd(every));
    if plans().pesos {
        format!("{} o {dollars}", fmt::cop(plan.cop(every).into()))
    } else {
        dollars
    }
}

pub(super) fn dollars(amount: i64) -> String {
    format!("US$ {}", fmt::int(amount))
}

/// The plans in columns. `act` writes what can be done with each one.
pub(super) fn columns(
    every: Every,
    own: Option<&Plan>,
    act: impl Fn(&'static Plan) -> Html,
) -> Html {
    html! {
        ul.plans role="list" {
            @for plan in &plans().all {
                li {
                    h3 { (plan.name) }
                    p { strong.price { (price(plan, every)) } " " (every.label()) }
                    p { (plan.line) }
                    div {
                        @if own.is_some_and(|own| own.id == plan.id) { p { (ui::mark(Mark::Full, "Tu plan")) } }
                        (act(plan))
                    }
                }
            }
        }
    }
}

/// How much of something a plan has, or that it has none.
fn most(plan: &Plan, what: Measure) -> String {
    match (what, plan.most(what)) {
        (_, 0) => "No".into(),
        (Measure::Files, most) => fmt::bytes(most as u64),
        (_, most) => fmt::int(most),
    }
}

fn has(yes: bool) -> String {
    if yes { "Sí" } else { "No" }.into()
}

const fn counted(what: Measure) -> &'static str {
    match what {
        Measure::People => "Personas",
        Measure::Watched => "Entidades, contratos, empresas y búsquedas que Traza sigue por ti",
        Measure::Checks => "Empresas que comparas con listas cada mes",
        Measure::Rows => "Filas que descargas cada mes",
        Measure::Questions => "Preguntas al asistente cada mes",
        Measure::Calls => "Respuestas a tu asistente y a tus sistemas cada mes",
        Measure::Files => "Espacio para documentos",
    }
}

/// Everything that tells the plans apart, read from the same numbers that set the limits.
pub(super) fn comparison() -> Html {
    let all = &plans().all;
    let row = |label: &str, value: &dyn Fn(&Plan) -> String| {
        let mut row = vec![cell(html! { strong { (label) } })];
        row.extend(all.iter().map(|plan| cell(value(plan))));
        row
    };
    let mut columns = vec![Column::new("")];
    columns.extend(all.iter().map(|plan| Column::new(&plan.name)));
    let mut table = ui::table(columns).label("Qué trae cada plan").compact();
    let sold = Product::ALL.iter().filter(|product| plans().sold(**product));
    for product in sold {
        table = table.row(row(product.label(), &|plan| has(plan.includes(*product))));
    }
    for what in Measure::ALL {
        table = table.row(row(counted(*what), &|plan| most(plan, *what)));
    }
    let table = table
        .row(row("Tu asistente de IA conectado a Traza", &|plan| has(plan.assistant)))
        .row(row("Avisos automáticos a otro sistema", &|plan| has(plan.notices)));
    html! { div.compare style=(format!("--n:{}", all.len())) { (table) } }
}

/// What someone should know before paying.
pub(super) fn conditions() -> Html {
    html! {
        ul {
            li { "Se renueva solo hasta que canceles, y lo cancelas desde tu cuenta. Usas el plan hasta el final de lo que pagaste." }
            li { "Al llegar a un límite puedes esperar al mes siguiente o cambiar de plan. No se borra nada ni se cobra de más." }
            li { "Cobra Polar, que muestra los impuestos antes de pagar y entrega el recibo. Traza no ve el número de tu tarjeta." }
            li { "Los datos son de las entidades que los publican. Comprueba en la fuente los plazos y los valores antes de presentar una oferta." }
        }
        p { a href="/terminos" { "Términos, cancelaciones y devoluciones" } }
    }
}
