//! Colombian lists published as tables of the open data portal. Four are read whole; the one of
//! disciplinary sanctions is only asked about one person at a time.

use chrono::{Days, Months, NaiveDate};
use rust_decimal::Decimal;
use traza_kit::{Result, text::words};
use traza_net::{
    Expr, Rec,
    lake::{Rows, Select, all, has_any, one_of},
};
use traza_web::App;

use super::entry::{Entry, Who, day};
use crate::{
    contracts::is_company,
    portal::{self, refused, whole},
};

pub const FISCAL: &str = "jr8e-e8tu";
pub const DISCIPLINARY: &str = "iaeu-rcn6";
pub const SECOP2: &str = "it5q-hg94";
pub const SECOP1: &str = "4n4q-k399";
pub const CONSUMER: &str = "73dx-n59j";
pub const HEALTH: &str = "rq4n-pzga";

/// None of these tables has more than a few thousand rows.
const ROWS: u32 = 50_000;
/// People with the same names that one question looks at.
const PEOPLE: u32 = 1_000;

/// Columns read from a list. What describes people beyond their name and number stays out.
fn columns(dataset: &str) -> &'static [&'static str] {
    match dataset {
        FISCAL => &[
            ":id",
            "identificaci_n",
            "n_mero_de_identificaci_n",
            "raz_n_social_de_la_entidad",
            "tipo_de_sanci_n_multa",
            "descripci_n_o_detalle_resumen",
            "fuente",
            "n_mero_de_resoluci_n_de_la",
            "fecha_de_firmeza_de_la_decisi",
            "monto_de_la_multa_o_sanci",
        ],
        SECOP2 => &[
            ":id",
            "nombre_entidad_creadora",
            "id_contrato",
            "numero_de_acto",
            "tipo_de_sancion",
            "descripcion_otro_tipo_de",
            "estado",
            "valor",
            "as_codigo_proveedor_objeto",
            "nombre_proveedor_objeto_de",
            "fecha_evento",
        ],
        SECOP1 => &[
            ":id",
            "nombre_entidad",
            "numero_de_resolucion",
            "documento_contratista",
            "nombre_contratista",
            "numero_de_contrato",
            "valor_sancion",
            "fecha_de_publicacion",
            "fecha_de_firmeza",
            "ruta_de_proceso",
        ],
        CONSUMER => &[
            ":id",
            "sector",
            "conducta",
            "valor",
            "multado",
            "fecha_emitida",
            "res_sancion",
            "radicado",
        ],
        HEALTH => &[
            ":id",
            "numero_proceso",
            "presunto_infractor",
            "identificaci_n",
            "producto",
            "motivo_sancion_naturaleza",
            "sancion",
            "smdlv",
            "fecha_firmeza",
        ],
        _ => &[
            ":id",
            "tipo_inhabilidad",
            "numero_identificacion",
            "primer_apellido",
            "segundo_apellido",
            "primer_nombre",
            "segundo_nombre",
            "sanciones",
            "duracion_anos",
            "duracion_mes",
            "duracion_dias",
            "autoridad",
            "fecha_efectos_juridicos",
            "numero_proceso",
        ],
    }
}

fn select(dataset: &str) -> Select {
    Select::from(dataset).columns(columns(dataset).iter().copied()).asc(":id").timeout(50)
}

/// Every row of a list.
pub async fn read(app: &App, dataset: &str) -> Result<(Vec<Entry>, Rows)> {
    let rows = portal::read(app, &select(dataset).limit(ROWS)).await?;
    Ok((rows.rows.iter().filter_map(|row| entry(dataset, row)).collect(), rows))
}

/// Disciplinary sanctions of one person, by document when it is known and by names otherwise.
pub async fn person(app: &App, number: Option<&str>, name: &str) -> Result<(Vec<Entry>, Rows)> {
    let wanted = match number {
        Some(number) => one_of("numero_identificacion", [number, &traza_kit::fmt::group(number)]),
        None => named(name)?,
    };
    let rows = portal::read(app, &select(DISCIPLINARY).filter(wanted).limit(PEOPLE)).await?;
    Ok((rows.rows.iter().filter_map(|row| entry(DISCIPLINARY, row)).collect(), rows))
}

/// Words that join surnames and say nothing about whose they are.
const JOINING: [&str; 6] = ["de", "del", "la", "las", "los", "y"];

/// One surname and one given name must be among the words that were written.
fn named(name: &str) -> Result<Expr> {
    let mut words = words(name);
    words.retain(|word| !JOINING.contains(&word.as_str()));
    if words.len() < 2 {
        return Err(refused("SCREENING_FULL_NAME_REQUIRED", "name"));
    }
    Ok(all([has_any("primer_apellido", &words), has_any("primer_nombre", &words)]))
}

/// Reads one row. `None` when it does not name anybody.
fn entry(dataset: &str, row: &Rec) -> Option<Entry> {
    let mut entry = match dataset {
        FISCAL => fiscal(row),
        SECOP2 => secop2(row),
        SECOP1 => secop1(row),
        CONSUMER => consumer(row),
        HEALTH => health(row),
        _ => disciplinary(row),
    }?;
    entry.country = Some("Colombia".into());
    if entry.who.is_none() {
        entry.who = entry
            .number
            .as_deref()
            .map(|number| if is_company(number) { Who::Company } else { Who::Person });
    }
    Some(entry)
}

fn named_in(row: &Rec, column: &str) -> Option<Entry> {
    let name = row.string(column)?;
    Some(Entry::new(row.text(":id").unwrap_or(&name), &name))
}

fn date(row: &Rec, column: &str) -> Option<String> {
    row.date(column).map(|day| day.to_string())
}

/// Money of a sanction. The sources write zero when they do not know it.
fn money(row: &Rec, column: &str) -> Option<Decimal> {
    row.decimal(column).filter(|value| !value.is_zero())
}

/// Joins what a source says about the reason of a sanction, each part once.
fn joined<'a>(parts: impl IntoIterator<Item = Option<&'a str>>) -> Option<String> {
    let mut out: Vec<String> = Vec::new();
    for part in parts.into_iter().flatten() {
        let part = sentence(part);
        if !out.contains(&part) {
            out.push(part);
        }
    }
    (!out.is_empty()).then(|| out.join(". "))
}

/// Text in capitals as a person would write it.
fn sentence(text: &str) -> String {
    let text = text.trim().trim_end_matches('.');
    if text.chars().any(char::is_lowercase) {
        return text.to_owned();
    }
    let lower = text.to_lowercase();
    let mut letters = lower.chars();
    letters.next().map(|first| first.to_uppercase().chain(letters).collect()).unwrap_or_default()
}

fn fiscal(row: &Rec) -> Option<Entry> {
    let mut entry = named_in(row, "raz_n_social_de_la_entidad")?;
    entry.number = row.nit("n_mero_de_identificaci_n").map(|number| number.base);
    entry.who = row.known("identificaci_n").map(|kind| {
        if kind.trim().eq_ignore_ascii_case("nit") { Who::Company } else { Who::Person }
    });
    entry.reason =
        joined([row.known("tipo_de_sanci_n_multa"), row.known("descripci_n_o_detalle_resumen")]);
    entry.authority = row.string("fuente");
    entry.reference = row.string("n_mero_de_resoluci_n_de_la");
    entry.since = date(row, "fecha_de_firmeza_de_la_decisi");
    entry.amount = row.known("monto_de_la_multa_o_sanci").and_then(pesos);
    Some(entry)
}

/// `$41.200.000` or `$41.200.000,50`.
fn pesos(text: &str) -> Option<Decimal> {
    let (whole, cents) = text.split_once(',').unwrap_or((text, ""));
    let digits = |text: &str| text.chars().filter(char::is_ascii_digit).collect::<String>();
    let value = format!("{}.{:0<1}", digits(whole), digits(cents));
    value.parse().ok().filter(|value: &Decimal| !value.is_zero())
}

fn secop2(row: &Rec) -> Option<Entry> {
    let mut entry = named_in(row, "nombre_proveedor_objeto_de")?;
    entry.account = row.text("as_codigo_proveedor_objeto").and_then(whole).map(str::to_owned);
    entry.reason = joined([row.known("tipo_de_sancion"), row.known("descripcion_otro_tipo_de")]);
    entry.authority = row.string("nombre_entidad_creadora");
    entry.status = row.string("estado");
    entry.reference = row.string("numero_de_acto").or_else(|| row.string("id_contrato"));
    entry.since = date(row, "fecha_evento");
    entry.amount = money(row, "valor");
    Some(entry)
}

fn secop1(row: &Rec) -> Option<Entry> {
    let mut entry = named_in(row, "nombre_contratista")?;
    entry.number = row.nit("documento_contratista").map(|number| number.base);
    entry.reason = row
        .known("numero_de_contrato")
        .map(|contract| format!("Multa o sanción en el contrato {contract}"));
    entry.authority = row.string("nombre_entidad");
    entry.reference =
        row.string("numero_de_resolucion").map(|number| format!("Resolución {number}"));
    entry.since = date(row, "fecha_de_firmeza").or_else(|| date(row, "fecha_de_publicacion"));
    entry.amount = money(row, "valor_sancion");
    entry.url =
        row.text("ruta_de_proceso").filter(|url| url.starts_with("https://")).map(Into::into);
    Some(entry)
}

fn consumer(row: &Rec) -> Option<Entry> {
    let mut entry = named_in(row, "multado")?;
    entry.reason = joined([row.known("conducta"), row.known("sector")]);
    entry.authority = Some("Superintendencia de Industria y Comercio".into());
    entry.reference = row.string("res_sancion").map(|number| format!("Resolución {number}"));
    entry.since = date(row, "fecha_emitida");
    entry.amount = money(row, "valor");
    Some(entry)
}

fn health(row: &Rec) -> Option<Entry> {
    let mut entry = named_in(row, "presunto_infractor")?;
    entry.number = row.nit("identificaci_n").map(|number| number.base);
    let fine = row.decimal("smdlv").filter(|days| !days.is_zero());
    let fine = fine.map(|days| {
        format!("Multa de {} salarios mínimos diarios", traza_kit::fmt::dec(days.normalize(), 0))
    });
    entry.reason = joined([
        fine.as_deref().or_else(|| row.known("sancion")),
        row.known("motivo_sancion_naturaleza"),
        row.known("producto"),
    ]);
    entry.authority = Some("INVIMA".into());
    entry.reference = row.string("numero_proceso").map(|number| format!("Proceso {number}"));
    entry.since = date(row, "fecha_firmeza");
    Some(entry)
}

fn disciplinary(row: &Rec) -> Option<Entry> {
    let names = ["primer_nombre", "segundo_nombre", "primer_apellido", "segundo_apellido"];
    let name = names.iter().filter_map(|part| row.known(part)).collect::<Vec<_>>().join(" ");
    if name.is_empty() {
        return None;
    }
    let mut entry = Entry::new(row.text(":id").unwrap_or(&name), &name);
    entry.who = Some(Who::Person);
    entry.number = row
        .text("numero_identificacion")
        .map(|text| text.chars().filter(char::is_ascii_digit).collect::<String>());
    entry.reason = joined([row.known("sanciones"), row.known("tipo_inhabilidad")]);
    entry.authority = row.string("autoridad");
    entry.reference = row.string("numero_proceso").map(|number| format!("Proceso {number}"));
    let since = row.text("fecha_efectos_juridicos").and_then(day);
    entry.since = since.map(|day| day.to_string());
    entry.until = since.and_then(|since| lasts(row, since));
    Some(entry)
}

/// Last day of a sanction that says how long it lasts.
fn lasts(row: &Rec, since: NaiveDate) -> Option<NaiveDate> {
    let part = |column: &str| row.integer(column).and_then(|value| u32::try_from(value).ok());
    let (years, months, days) =
        (part("duracion_anos"), part("duracion_mes"), part("duracion_dias"));
    let months = years.unwrap_or(0).checked_mul(12)?.checked_add(months.unwrap_or(0))?;
    let days = days.unwrap_or(0);
    if months == 0 && days == 0 {
        return None;
    }
    since.checked_add_months(Months::new(months))?.checked_add_days(Days::new(days.into()))
}
