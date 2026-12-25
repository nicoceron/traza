//! Stands in for the national portal, for the slice that downloads its tables and for the switch
//! that puts the samples and takes them away.

use std::{collections::BTreeMap, fs};

use parking_lot::Mutex;
use serde::Deserialize;
use serde_json::{Map, Value, json};
use traza_kit::{At, Error, Str, sha256, unchecked};
use traza_net::Lake;
use traza_source::{
    check,
    reader::{self, COMPANIES, Table},
};
use traza_web::{Caller, Form, Json, Out, Path, Response, Routes, redirect_with};

const LAYERS: [&str; 2] =
    [include_str!("../sample/layers.json"), include_str!("../sample/torrential.json")];

const VERSIONS: &str = "/source-operations/versiones";

/// Company, tax number, department, city, main activity and revenue of its last year.
const CAST: [[&str; 6]; 8] = [
    ["Papeles del Llano SAS", "999000101", "BOGOTA D.C.", "BOGOTA D.C.", "4761", "8450000"],
    ["Oficina Clara Ltda", "999000102", "ANTIOQUIA", "MEDELLIN", "4669", "5120000"],
    ["Suministros Andinos de Muestra SAS", "999000103", "VALLE", "CALI", "4690", "12800000"],
    ["Construcciones Río Claro SAS", "999000104", "SANTANDER", "BUCARAMANGA", "4290", "31500000"],
    ["Café Monte Verde SAS", "999000105", "CALDAS", "MANIZALES", "1061", "9700000"],
    ["Transportes La Muestra SAS", "999000106", "ATLANTICO", "BARRANQUILLA", "4923", "7600000"],
    ["Lácteos del Ejemplo SA", "999000107", "BOYACA", "TUNJA", "1040", "15200000"],
    ["Textiles Inventados Ltda", "999000108", "TOLIMA", "IBAGUE", "1410", "4300000"],
];

/// How a download of the directory differs from the first one.
#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Edition {
    /// A company that arrives. With it, one leaves and another changes its name.
    nueva: Option<Str<3, 120>>,
    /// A column that the source no longer sends.
    sin: Option<Str<1, 80>>,
}
unchecked!(Edition);

fn reports(
    [name, nit, department, city, activity, revenue]: [&str; 6],
    years: &[i64],
) -> Vec<Value> {
    let report = |year: &i64| {
        json!({
            "nit": nit, "raz_n_social": name, "a_o_de_corte": year.to_string(),
            "supervisor": "SUPERSOCIEDADES", "regi_n": "Ejemplo",
            "departamento_domicilio": department, "ciudad_domicilio": city,
            "ciiu": activity, "macrosector": "Ejemplo",
            "ingresos_operacionales": revenue, "ganancia_p_rdida": "120000",
            "total_activos": revenue, "total_pasivos": "900000", "total_patrimonio": "800000",
        })
    };
    years.iter().map(report).collect()
}

/// Every table of this server.
pub fn samples() -> Vec<String> {
    let mut all = vec![companies(&Edition::default()), registry()];
    all.extend(LAYERS.map(str::to_owned));
    all
}

fn companies(edition: &Edition) -> String {
    let mut rows = Vec::new();
    for mut row in CAST {
        match (&edition.nueva, row[1]) {
            (None, _) => rows.extend(reports(row, &[2023, 2024])),
            (Some(_), "999000106") => {}
            (Some(_), "999000105") => {
                row[0] = "Café Monte Verde y Compañía SAS";
                rows.extend(reports(row, &[2025]));
            }
            (Some(_), _) => rows.extend(reports(row, &[2024, 2025])),
        }
    }
    if let Some(name) = &edition.nueva {
        let number = u64::from_str_radix(&sha256(name.as_str())[..12], 16).unwrap_or_default();
        let nit = format!("9991{:05}", number % 100_000);
        rows.extend(reports([name, &nit, "META", "VILLAVICENCIO", "4761", "2100000"], &[2025]));
    }
    table(&COMPANIES, "Empresas que reportan a Supersociedades (ejemplo)", rows, &edition.sin)
}

fn registry() -> String {
    let table_of = reader::tables("company_directory").iter().find(|table| *table != &COMPANIES);
    let rows = CAST.iter().map(|[name, nit, ..]| {
        json!({
            "codigo_camara": "04", "camara_comercio": "EJEMPLO", "matricula": nit, "nit": nit,
            "razon_social": name, "digito_verificacion": "1",
            "codigo_organizacion_juridica": "16",
            "organizacion_juridica": "SOCIEDAD POR ACCIONES SIMPLIFICADA",
            "codigo_categoria_matricula": "01",
            "categoria_matricula": "SOCIEDAD ó PERSONA JURIDICA PRINCIPAL ó ESAL",
            "codigo_estado_matricula": "01", "estado_matricula": "ACTIVA",
        })
    });
    table(
        table_of.expect("the directory reads two tables"),
        "Registro Único Empresarial (ejemplo)",
        rows.collect(),
        &None,
    )
}

fn table(table: &Table, name: &str, rows: Vec<Value>, without: &Option<Str<1, 80>>) -> String {
    let kept = |column: &str| without.as_ref().is_none_or(|gone| gone.as_str() != column);
    let columns: Vec<_> = table.columns.iter().filter(|(column, _)| kept(column)).collect();
    let rows: Vec<Map<String, Value>> = rows
        .into_iter()
        .filter_map(|row| row.as_object().cloned())
        .map(|row| row.into_iter().filter(|(column, _)| kept(column)).collect())
        .collect();
    json!({"dataset": table.dataset, "name": name, "columns": columns, "rows": rows}).to_string()
}

/// Columns that the portal stopped publishing, by table.
#[derive(Default)]
pub struct Published(Mutex<BTreeMap<String, String>>);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    tabla: Str<9, 9>,
    /// The column that disappears. Without it, the table is whole again.
    sin: Option<Str<1, 80>>,
}
unchecked!(Change);

pub fn routes() -> Routes {
    Routes::new()
        .page("/api/views/{file}", describe)
        .form("/muestra/portal", publish)
        .form("/muestra/descarga", download)
        .form("/muestra/ejemplos", switch)
        .form("/muestra/dano/{id}", damage)
}

/// What the portal says about a table: the columns that the readers of Traza were written for.
async fn describe(caller: Caller, Path(file): Path<String>) -> Out<Json<Value>> {
    let dataset = file.trim_end_matches(".json");
    let gone = caller.get::<Published>().0.lock().get(dataset).cloned();
    let columns: BTreeMap<&str, &str> = check::GROUPS
        .iter()
        .flat_map(|id| reader::tables(id))
        .filter(|table| table.dataset == dataset)
        .flat_map(|table| table.columns)
        .copied()
        .collect();
    if columns.is_empty() {
        return Err(Error::missing("NOT_FOUND", "El portal de ejemplo no tiene esa tabla.").into());
    }
    let columns: Vec<Value> = columns
        .into_iter()
        .filter(|(column, _)| gone.as_deref() != Some(column))
        .map(|(column, kind)| json!({"fieldName": column, "dataTypeName": kind}))
        .collect();
    Ok(Json(json!({
        "name": format!("Tabla {dataset} (ejemplo)"), "licenseId": "CC_40_BY_SA",
        "rowsUpdatedAt": At::now().local().timestamp(), "columns": columns,
    })))
}

async fn publish(caller: Caller, Form(_, form): Form<Change>) -> Out<Response> {
    let mut published = caller.get::<Published>().0.lock();
    match form.sin {
        Some(column) => published.insert(form.tabla.into_string(), column.into_string()),
        None => published.remove(form.tabla.as_str()),
    };
    Ok(redirect_with("/source-operations", "El portal de ejemplo cambió"))
}

async fn download(caller: Caller, Form(_, form): Form<Edition>) -> Out<Response> {
    caller.get::<Lake>().load_sample(&companies(&form))?;
    Ok(redirect_with(VERSIONS, "Llegó una descarga de ejemplo"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Switch {
    /// Whether the samples stay.
    quedan: bool,
}
unchecked!(Switch);

/// Does what Traza does when somebody chooses where its data comes from.
async fn switch(caller: Caller, Form(_, form): Form<Switch>) -> Out<Response> {
    let lake = caller.get::<Lake>();
    for table in lake.downloaded()?.iter().filter(|table| table.manifest.sample) {
        lake.drop_table(&table.manifest.dataset)?;
    }
    if form.quedan {
        for sample in samples() {
            lake.load_sample(&sample)?;
        }
    }
    Ok(redirect_with(VERSIONS, "Los ejemplos cambiaron"))
}

/// Does what a bad disk does. A layer loses its file. The directory that people read and the
/// version it came from stop being tables.
async fn damage(caller: Caller, Path(id): Path<String>) -> Out<Response> {
    let (lake, folder) = (caller.get::<Lake>(), caller.cfg.data.join("lake"));
    if let Some(layer) = id.strip_prefix("geo:") {
        for table in lake.downloaded()? {
            let dataset = &table.manifest.dataset;
            if dataset.starts_with(&format!("geo-{layer}-")) {
                lake.drop_table(dataset)?;
            }
        }
        return Ok(redirect_with(format!("/source-operations/{id}"), "La capa perdió su archivo"));
    }
    let mut files = vec![folder.join(format!("{}.sqlite", COMPANIES.dataset))];
    if let Some(sha256) = lake.accepted(COMPANIES.dataset)? {
        let shelf = folder.join("versions").join(COMPANIES.dataset);
        files.push(shelf.join(format!("{sha256}.sqlite")));
    }
    for file in files {
        let broken = file.with_extension("broken");
        fs::write(&broken, "Esto ya no es una tabla.").map_err(Error::from)?;
        fs::rename(broken, file).map_err(Error::from)?;
    }
    Ok(redirect_with(VERSIONS, "El directorio guardado se dañó"))
}
