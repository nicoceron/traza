//! Every component on one page, for design review.
//!
//! `cargo run -p traza-web --example gallery` and open <http://localhost:3900>.

use std::sync::Arc;

use traza_db::{Db, Pepper};
use traza_kit::At;
use traza_web::{
    App, Config, Gate, Mode, Page, Routes, Via, Viewer, html, serve,
    ui::{self, Column, Item, Line, Mark, Origin, Section, Tab, Tone, cell, chart},
};

struct Owner;

impl Gate for Owner {
    fn identify(
        &self,
        _: &App,
        _: &http::request::Parts,
        _: &str,
    ) -> traza_kit::Result<Option<Viewer>> {
        Ok(Some(Viewer {
            principal: "usr_local".into(),
            tenant: Some("cpdi-default".into()),
            name: "Laura Quintero".into(),
            email: None,
            workspace: "Este computador".into(),
            roles: vec!["platform_admin".into()],
            permissions: vec!["*".into()],
            via: Via::Local,
            csrf: None,
            suspended: false,
            news: None,
            through: None,
        }))
    }
    fn admits(&self, _: &App, _: &Viewer, _: &str) -> traza_kit::Result<()> {
        Ok(())
    }
}

async fn gallery() -> Page {
    let pesos = |value: f64| format!("$ {} M", traza_kit::fmt::float(value, 0));
    let percent = |value: f64| format!("{} %", traza_kit::fmt::float(value, 1));
    let months: Vec<String> =
        ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
            .map(Into::into)
            .into();
    let wave = |base: f64, size: f64| -> Vec<Option<f64>> {
        (0..12).map(|m| Some(base + size * f64::from(m).sin().abs() * f64::from(m + 3))).collect()
    };
    Page::new("Alcaldía de Zipaquirá", Section::Buyers)
        .crumb("/customers", "Compradores")
        .lead("Compró papelería y suministros de oficina en 14 procesos durante los últimos dos años.")
        .actions(html! {
            (ui::main_btn("/cases", "Abrir caso")) (ui::btn("#", "Vigilar cambios"))
            (ui::button_dialog("dialogo", "Compartir", "")) (ui::link_btn("#", "Ver en SECOP II"))
        })
        .origin(Origin::new("SECOP II, contratos electrónicos").href("https://www.datos.gov.co").at(At::now()))
        .origin(Origin::new("DIVIPOLA").note("Vigente desde enero de 2026"))
        .body(html! {
            (ui::tabs("Partes", &[
                Tab::new("/", "Resumen"), Tab::new("/procesos", "Procesos").count(14),
                Tab::new("/contratos", "Contratos").count(1212), Tab::new("/personas", "Contactos"),
            ]))
            (ui::figures([("$ 482 millones", "contratados desde 2024"), ("14", "procesos de papelería"), ("21 días", "entre publicación y cierre")]))
            section {
                h2 { "Convenciones" }
                (ui::legend(&Line::LEGEND))
                div.row { (ui::mark(Mark::Open, "Pendiente")) (ui::mark(Mark::Half, "En curso")) (ui::mark(Mark::Full, "Aprobado")) (ui::mark(Mark::Due, "Vence hoy")) (ui::mark(Mark::Stop, "Descartado")) (ui::line_with(Line::Missing, "Fuente sin respuesta")) }
            }
            section {
                h2 { "Procesos recientes" }
                (ui::table([Column::new("Proceso"), Column::new("Modalidad"), Column::num("Valor").sort("valor"), Column::fit("Estado"), Column::fit("Dato")])
                    .rows([
                        ("Suministro de papelería y útiles de oficina para las dependencias", "CO1.PCCNTR.6712345", "Mínima cuantía", "$ 48.250.000", Mark::Half, "En evaluación", Line::Literal),
                        ("Adquisición de tóner y elementos de impresión", "CO1.PCCNTR.6698112", "Selección abreviada", "$ 126.900.000", Mark::Full, "Adjudicado", Line::Verified),
                        ("Compra de resmas para instituciones educativas", "CO1.PCCNTR.6610021", "Contratación directa", "$ 12.000.000", Mark::Stop, "Desierto", Line::Inferred),
                    ].map(|(name, id, kind, value, mark, state, line)| vec![
                        cell(html! { a href="#" { (name) } small { (id) } }), cell(kind), cell(value), cell(ui::mark(mark, state)), cell(ui::line(line)),
                    ])))
                (ui::pager_for(2, 9))
            }
            div.cols style="--col:26rem" {
                (chart::Chart { title: "Compras por mes", note: "Millones de pesos adjudicados en 2025.", axis: "Mes", format: &pesos }
                    .columns(&months, &wave(20.0, 9.0)))
                (chart::Chart { title: "Papelería y tecnología", note: "Millones de pesos por mes.", axis: "Mes", format: &pesos }
                    .lines(&months, &[
                        chart::Series { name: "Papelería".into(), values: wave(24.0, 5.0) },
                        chart::Series { name: "Tecnología".into(), values: wave(60.0, 11.0) },
                    ]))
                (chart::Chart { title: "Hogares con internet", note: "Estimación e intervalo de confianza del 95 %.", axis: "Departamento", format: &percent }
                    .intervals(&[("Cundinamarca".into(), 71.2, 73.0, 74.8), ("Boyacá".into(), 58.0, 61.4, 64.8), ("Chocó".into(), 24.1, 28.9, 33.7)]))
                (chart::Chart { title: "Cómo contrata", note: "Valor por modalidad.", axis: "Modalidad", format: &pesos }
                    .parts(&[("Licitación".into(), 210.0), ("Mínima cuantía".into(), 130.0), ("Directa".into(), 95.0), ("Convenio".into(), 12.0)]))
            }
            div.split {
                section {
                    h2 { "Registrar una tarea" }
                    (ui::form("/tareas", html! {
                        (ui::text("title", "Qué hay que hacer").placeholder("Llamar a la oficina de contratación").max(200))
                        (ui::select("owner", "Responsable", ui::choices([("1", "Laura Quintero"), ("2", "Andrés Mejía")])))
                        (ui::date("due", "Fecha límite").optional())
                        (ui::money("value", "Valor estimado").hint("Sin centavos. Ejemplo 48.250.000"))
                        (ui::radios("kind", "Prioridad", &ui::choices([("a", "Normal"), ("b", "Alta")]), "a"))
                        (ui::multi("tags", "Avisar a", &[ui::Choice::new("x", "Equipo comercial").hint("4 personas"), ui::Choice::new("y", "Revisión").hint("2 personas")], &["x"]))
                        (ui::textarea("note", "Nota").optional())
                        (ui::submit("Guardar tarea"))
                    }))
                }
                aside.stack {
                    section { h2 { "Entidad" }
                        (ui::facts_lines([("NIT", html! { "899.999.318-6" }), ("Orden", html! { "Territorial" }), ("Municipio", html! { "Zipaquirá, Cundinamarca" })])) }
                    section { h2 { "Lo que pasó" }
                        (ui::history(&[(At::now(), html! { "Andrés aprobó la decisión" }, None), (At::now(), html! { "Laura abrió el caso" }, Some(html! { "Desde la búsqueda de compradores" }))])) }
                }
            }
            section {
                h2 { "Mensajes" }
                div.stack.tight {
                    (ui::note(Tone::Info, "", "Traza leyó 50 de 1.212 contratos. Pide el resto si lo necesitas."))
                    (ui::note(Tone::Good, "Caso aprobado", "Ya puedes generar el informe."))
                    (ui::note(Tone::Warn, "La fuente cambió", "SECOP II renombró dos columnas el martes."))
                    (ui::note(Tone::Review, "Hay dos posibles coincidencias", "Compara el nombre y el NIT antes de decidir."))
                    (ui::note(Tone::Bad, "No se guardó", "Alguien cambió este caso mientras lo editabas."))
                }
            }
            section { h2 { "Casos" }
                (ui::items([
                    Item::new("#", "Papelería para alcaldías de Sabana Centro").body("Decidir si presentar oferta antes del cierre.").meta(ui::mark(Mark::Due, "Vence mañana")).meta("Laura Quintero").aside("$ 482 millones"),
                    Item::new("#", "Revisión de Suministros Andinos S.A.S.").meta(ui::mark(Mark::Half, "En revisión")).meta("Andrés Mejía").aside("NIT 900.123.456-8"),
                ])) }
            (ui::figure_list(&[("Salud y protección social".into(), Some("#".into()), 100.0, "1.204".into()), ("Educación".into(), Some("#".into()), 71.0, "856".into()), ("Transporte".into(), Some("#".into()), 22.0, "268".into())]))
            (ui::steps(&["Hallazgo", "Evidencia", "Decisión", "Informe"], 2))
            (ui::empty("Todavía no hay contratos", "Traza no ha leído esta entidad. La consulta tarda unos segundos.", ui::main_btn("#", "Consultar SECOP II")))
            (ui::more("Cómo se calculó", "Suma de contratos firmados, sin adiciones."))
            (ui::dialog("dialogo", "Compartir con otra persona", html! { (ui::form("/compartir", html! { (ui::email("email", "Correo")) (ui::submit("Crear enlace")) })) }))
        })
}

#[tokio::main]
async fn main() {
    let data = std::env::temp_dir().join("traza-gallery");
    let cfg = Config {
        mode: Mode::Local,
        bind: ([127, 0, 0, 1], 3900).into(),
        origin: "http://localhost:3900".parse().unwrap(),
        release: "gallery",
        jobs: false,
        pace: None,
        data: data.clone(),
    };
    let app = App::new(
        cfg.clone(),
        Db::open(&data.join("app.sqlite"), false).unwrap(),
        Pepper::open(&data.join("pepper")).unwrap(),
    )
    .gate(Owner)
    .with(ui::LiveStatus(Box::new(|| ui::Live {
        on: false,
        label: "Sin conexión a fuentes".into(),
    })));
    let listener = tokio::net::TcpListener::bind(cfg.bind).await.unwrap();
    let routes = Routes::new().page("/", gallery);
    serve(Arc::new(app), routes, listener, std::future::pending()).await.unwrap();
}
