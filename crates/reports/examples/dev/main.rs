//! `cargo run -p traza-reports --example dev` and open <http://localhost:3916/lists>.
//!
//! Made-up companies and list answers stand in for the slices that read sources.

mod keeping;
mod people;

use http::Method;
use serde::Deserialize;
use serde_json::json;
use traza_cases::{
    Cases, Draft, Found, Hook,
    buyer::{Observation, SaveOpportunity, Snapshot},
    opportunity,
    work::{AtRevision, Evidence, EvidenceKind},
};
use traza_kit::{At, Error, Identifier, Result, digest, fmt, text::fold, unchecked};
use traza_web::{
    App, Caller, Created, Form, Html, Json, Key, Out, Path, Query, Response, html, redirect_with,
    ui::{
        self, Column, Line, Mark, Tone,
        chart::{Chart, Series},
    },
};

const COMPANIES: [(&str, &str, &str); 5] = [
    ("Papeles del Llano SAS", "999000101", "Bogotá D.C."),
    ("Oficina Clara Ltda", "999000102", "Medellín"),
    ("Suministros Andinos de Muestra SAS", "999000103", "Cali"),
    ("Construcciones Río Claro SAS", "999000104", "Bucaramanga"),
    ("Café Monte Verde SAS", "999000105", "Manizales"),
];

struct Sample;

impl Hook for Sample {
    fn companies<'a>(&'a self, _: &'a App, ids: &'a [Identifier]) -> Found<'a, Vec<Evidence>> {
        Some(Box::pin(async move { ids.iter().map(company).collect() }))
    }

    fn nit<'a>(&'a self, _: &'a App, id: &'a Identifier) -> Found<'a, String> {
        Some(Box::pin(async move { Ok(known(id)?.1.to_owned()) }))
    }

    /// Draws every kind of part that other slices put in their evidence.
    fn show(&self, item: &Evidence) -> Option<Html> {
        match item.kind {
            EvidenceKind::Directory => Some(card(item)),
            EvidenceKind::Market => Some(figures()),
            _ => None,
        }
    }
}

fn card(item: &Evidence) -> Html {
    let text = |name: &str| html! { (item.text(name).unwrap_or("Sin dato")) };
    html! {
        p { "Así aparece en " a href="https://example.org/directorio" { "el directorio de muestra" } "." }
        (ui::facts([("NIT", text("tax_id")), ("Ciudad", text("city")), ("Estado", html! { "Activa" }), ("Actividad", html! { "Comercio al por menor de libros, periódicos y artículos de papelería (4761)" })]))
        (ui::note(Tone::Warn, "La misma fuente usa más de un nombre para este NIT", "Confirma cuál es el nombre vigente antes de decidir."))
        p { a href={ "/suppliers/" (item.source_identity) } { "Ver todo lo que se sabe de esta empresa" } }
    }
}

/// Made-up amounts for every chart.
fn figures() -> Html {
    let months: Vec<String> =
        ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
            .map(String::from)
            .into();
    let money = |value: f64| fmt::cop_short((value as i64).into());
    let chart = |title, note, axis| Chart { title, note, axis, format: &money };
    let some =
        |values: [f64; 12]| values.into_iter().map(|value| Some(value * 1e6)).collect::<Vec<_>>();
    let bought = [
        Series {
            name: "Papelería".into(),
            values: some([32.0, 41.0, 58.0, 44.0, 39.0, 61.0, 72.0, 55.0, 48.0, 66.0, 81.0, 95.0]),
        },
        Series {
            name: "Tóner".into(),
            values: vec![
                Some(12e6),
                Some(15e6),
                None,
                Some(18e6),
                Some(22e6),
                Some(19e6),
                Some(25e6),
                Some(24e6),
                None,
                Some(28e6),
                Some(31e6),
                Some(36e6),
            ],
        },
    ];
    let change = some([4.0, -2.0, 6.0, -5.0, 1.0, 8.0, 3.0, -4.0, 2.0, 7.0, 5.0, 9.0]);
    html! {
        (ui::figures([("$ 692 M", "Compras de papelería en 2025"), ("48", "Contratos"), ("17", "Entidades")]))
        p { (ui::line_with(Line::Inferred, "La serie une contratos con descripciones parecidas")) }
        (chart("Compras públicas de papelería en Bogotá", "Valor de los contratos firmados cada mes de 2025", "Mes").lines(&months, &bought))
        (chart("Cambio frente al mes anterior", "", "Mes").columns(&months, &change))
        (chart("Precio de una resma", "Estimación con intervalo del 90 %", "Ciudad").intervals(&[
            ("Bogotá".into(), 14e3, 17e3, 21e3), ("Medellín".into(), 15e3, 18.5e3, 20e3), ("Cali y su área metropolitana".into(), 12e3, 16e3, 23e3),
        ]))
        (chart("Quién compra", "Parte del valor total", "Comprador").parts(&[("Alcaldías".into(), 410e6), ("Hospitales".into(), 180e6), ("Colegios".into(), 72e6), ("Otros".into(), 30e6)]))
        (ui::figure_list(&[
            ("Alcaldía de Ejemplo".into(), Some("/buyers/999000201".into()), 100.0, "$ 210 M".into()),
            ("Hospital San Ejemplo ESE".into(), None, 61.0, "$ 128 M".into()),
            ("Gobernación de Muestra".into(), None, 34.5, "$ 72 M".into()),
        ]))
        (ui::more("Contratos que no entraron", html! { ul { li { "Tres contratos sin valor publicado." } li { "Un contrato repetido en la fuente." } } }))
        (records())
    }
}

/// Lists of records, bars with their proportion and a table with a column of buttons.
fn records() -> Html {
    let part = |name: &str, share: f64, count: &str, rate: &str| {
        html! {
            div {
                span.name { (name) }
                span.track { i style=(format!("--v:{share:.2}")) {} }
                span.num { (count) small { (rate) } }
            }
        }
    };
    let row = |name: &str, value: &str| {
        let open = html! { button.btn.small type="button" { "Abrir" } };
        vec![ui::cell(name), ui::cell(value), ui::cell(open)]
    };
    html! {
        p.strong { "Contratos de ejemplo" }
        (ui::items([
            ui::Item::new("/purchases/1", "Papelería para la Alcaldía de Ejemplo").body("Suministro de resmas y carpetas.").meta("Firmado el 3 mar 2025").meta("$ 48 millones").meta(ui::mark(Mark::Full, "Terminado")),
            ui::Item::new("https://example.org/contrato/2", "Tóner para el Hospital San Ejemplo ESE").meta("Firmado el 9 jun 2025").meta("$ 21 millones"),
        ]))
        figure.chart aria-label="Tamaño de los compradores" {
            figcaption { b { "Tamaño de los compradores" } span { "Tres sin dato." } }
            div.rows { (part("Municipios pequeños", 100.0, "1.234", "61 %")) (part("Ciudades", 64.0, "789", "39 %")) }
        }
        (ui::table([Column::new("Modalidad"), Column::num("Contratos"), Column::new("")]).caption("Cómo se contrató").rows([row("Mínima cuantía", "31"), row("Selección abreviada", "17")]))
    }
}

fn candidate(name: &str) -> String {
    format!("company-candidate-{}", digest(&name))
}

fn known(id: &Identifier) -> Result<(&'static str, &'static str, &'static str)> {
    let found = COMPANIES.into_iter().find(|(name, ..)| candidate(name) == **id);
    found.ok_or_else(|| Error::missing("COMPANY_NOT_FOUND", "No encontramos esa empresa."))
}

fn company(id: &Identifier) -> Result<Evidence> {
    let (name, nit, city) = known(id)?;
    let payload = json!({"name": name, "tax_id": nit, "city": city, "sample": true});
    Evidence::new(EvidenceKind::Directory, id, "muestra-1", &payload, true, At::now())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    query: String,
    #[serde(default)]
    limit: Option<usize>,
}
unchecked!(Asked);

/// The search of companies, which belongs to another slice.
async fn discover(_: Caller, Query(asked): Query<Asked>) -> Out<Json<serde_json::Value>> {
    let words = fold(&asked.query);
    let found = COMPANIES.iter().filter(|(name, ..)| fold(name).contains(&words));
    let found = found.map(|(name, ..)| json!({"candidate_id": candidate(name), "name": name}));
    let found: Vec<_> = found.take(asked.limit.unwrap_or(5)).collect();
    Ok(Json(json!({"candidates": found})))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Typed {
    q: String,
}
unchecked!(Typed);

/// What the search box offers while someone types. The page belongs to another slice, and what
/// it finds here is ours.
async fn offered(caller: Caller, Query(typed): Query<Typed>) -> Out<Html> {
    let hits = caller.app.find_all(&caller, &typed.q, 5)?;
    Ok(
        html! { @for hit in hits { a href=(hit.href) role="option" { (hit.title) " " small { (hit.detail) } } } },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Lists {
    revision: i64,
}
unchecked!(Lists);

/// Answers as if both official lists had been read: one without results, one with a similar name.
async fn lists(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Lists>,
) -> Out<Response> {
    let answer = |source: &str, status: &str, candidates: serde_json::Value| {
        let check = json!({"source_id": source, "status": status, "candidates": candidates,
            "evidence": [{"sha256": digest(&source)}]});
        let payload = json!({"check": check});
        Evidence::new(EvidenceKind::Screening, source, "muestra-1", &payload, true, At::now())
    };
    let found = vec![
        answer("OFAC_SDN", "no_name_candidate", json!([]))?,
        answer("UN_SECURITY_COUNCIL", "matched", json!([{"name": "Papeles del Llano"}]))?,
    ];
    let body = AtRevision { expected_revision: form.revision };
    caller.write(|tx| caller.get::<Cases>().capture_screening(tx, &case, &body, found, &key))?;
    Ok(redirect_with(format!("/cases/{case}/verificaciones"), "Listas consultadas"))
}

/// Adds made-up figures to a case: some that a slice draws, and some that nobody does.
async fn numbers(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Lists>,
) -> Out<Response> {
    let seen = |kind, name: &str, payload: serde_json::Value| {
        Evidence::new(kind, name, "muestra-1", &payload, true, At::now())
    };
    let drawn =
        seen(EvidenceKind::Market, "cifras", json!({"name": "Compras públicas de papelería"}))?;
    let plain = seen(
        EvidenceKind::Survey,
        "encuesta",
        json!({
            "name": "Encuesta de hábitos de compra", "period": "2025", "population": 1200, "status": "closed_wave",
            "items": [
                {"name": "Compra cada mes", "value": 41.5, "date": "2025-06-30"},
                {"name": "Compra cada trimestre", "value": 33, "date": "2025-06-30"},
                {"name": "No sabe", "value": null, "date": "2025-06-30"},
            ],
            "limitations": ["Solo cubre empresas con más de diez empleados.", "La respuesta fue voluntaria."],
            "sample_sha256": digest(&"encuesta"),
        }),
    )?;
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        let prior = cases.get(tx, &case, Some(form.revision))?;
        let mut draft = Draft::from(&prior);
        draft.keep(drawn);
        draft.keep(plain);
        cases.append(tx, &prior, draft, &key, &digest(&json!([case, "cifras"])))
    })?;
    Ok(redirect_with(format!("/cases/{case}/evidencia"), "Cifras guardadas"))
}

/// Saves three made-up public purchases, as if a person had chosen them in a search.
async fn purchases(caller: Caller, Key(key): Key) -> Out<Created<serde_json::Value>> {
    let row = |number: usize,
               buyer: &str,
               city: &str,
               what: &str,
               status: Option<&str>,
               end: Option<&str>| {
        let source_row = format!("fila-{number}");
        Observation {
            observation_id: Observation::id("muestra", &source_row),
            source_row_id: source_row,
            record_id: format!("MUESTRA-2026-{number:03}"),
            buyer_name: buyer.into(),
            buyer_identifier: None,
            buyer_department: Some(city.into()),
            buyer_city: Some(city.into()),
            description: what.into(),
            classification: None,
            source_status: status.map(str::to_owned),
            reference_date: Some("2026-11-18T00:00:00.000".into()),
            end_date: end.map(str::to_owned),
            source_url: Some("https://community.secop.gov.co/muestra".into()),
        }
    };
    let rows = vec![
        row(
            1,
            "Alcaldía de Ejemplo",
            "Bogotá D.C.",
            "Suministro de papelería y útiles de oficina para las sedes administrativas",
            Some("Presentación de oferta"),
            Some("2027-01-20"),
        ),
        row(
            2,
            "Hospital San Ejemplo ESE",
            "Medellín",
            "Resmas de papel carta y oficio",
            None,
            None,
        ),
        row(
            3,
            "Gobernación de Muestra",
            "Cali",
            "Tóner y papelería para 2027",
            Some("Adjudicado"),
            Some("2026-12-01"),
        ),
    ];
    let ids: Vec<&String> = rows.iter().take(2).map(|row| &row.observation_id).collect();
    let snapshot: Snapshot = serde_json::from_value(json!({
        "schema_version": "buyer-snapshot/1", "snapshot_id": "", "scope": {"stage": "processes", "term": "papelería", "year": 2026},
        "dataset_id": "muestra", "source_url": "https://www.datos.gov.co/muestra", "source_revision": "muestra-1",
        "date_basis": "publicación", "geography_basis": "entidad", "observed_at": At::now(),
        "query_sha256": digest(&"consulta"), "schema_sha256": digest(&"esquema"), "projection_sha256": "",
        "rows": rows, "returned_count": 3, "truncated": false, "limitations": ["Solo trae procesos publicados."],
    }))?;
    let snapshot = snapshot.seal()?;
    let body: SaveOpportunity = serde_json::from_value(json!({
        "snapshot_id": snapshot.snapshot_id, "observation_ids": ids,
        "title": "Papelería para la Alcaldía de Ejemplo", "offering_kind": "goods",
    }))?;
    let saved = caller.write(|tx| opportunity::save(tx, &body, &snapshot, &key))?;
    Ok(Created(json!({"case_id": saved.case_id})))
}

#[tokio::main]
async fn main() -> Result<()> {
    for (name, ..) in COMPANIES {
        let id = candidate(name);
        println!("{name}: http://localhost:3916/cases/nuevo?tipo=relationship&empresa={id}");
    }
    let routes = traza_cases::routes()
        .page("/sugerencias", offered)
        .form("/cases/{case}/listas", lists)
        .form("/cases/{case}/cifras", numbers)
        .api(Method::POST, "/v1/muestra/compras", "sample.purchases", purchases)
        .api(Method::GET, "/v1/organizations/discover", "organizations.discover", discover)
        .merge(keeping::routes())
        .merge(traza_reports::routes());
    traza_access::dev::serve(3916, &[], routes, |app| {
        people::arrive(&app.db).expect("the sample people are valid");
        let app = app.gate(people::Door);
        traza_reports::install(app.with(Cases::new().hook(Sample).hook(traza_reports::Hooks)))
    })
    .await
}
