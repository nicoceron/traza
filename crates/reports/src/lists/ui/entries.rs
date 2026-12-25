//! The entries of a list, by name, with search and download.

use axum::response::IntoResponse as _;
use http::header;
use serde::Deserialize;
use traza_kit::{choice, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, axum, html,
    ui::{self, Tone},
};

use super::Frame;
use crate::{
    lists::{
        model::{Cell, Entry, EntryNit},
        search, transfer,
    },
    tabular,
};

const PAGE: usize = 50;
/// Results of a search that are shown before asking for more letters.
const FOUND: usize = 100;

pub fn routes() -> Routes {
    Routes::new()
        .page("/lists/{list}", open)
        .form("/lists/{list}", search)
        .form("/lists/{list}/descargar", download)
        .page("/lists/modelo.xlsx", model)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct At {
    version: Option<i64>,
    pagina: Option<usize>,
}

/// What people look for goes in the body of the request, so names never end up in an address.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Search {
    #[serde(default)]
    q: Cell<120>,
    version: Option<i64>,
}

choice! {
    enum Format { Excel = "xlsx" => "Excel", Csv = "csv" => "CSV" }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Download {
    version: Option<i64>,
    format: Format,
}
unchecked!(At, Search, Download);

async fn open(caller: Caller, Path(list): Path<String>, Query(at): Query<At>) -> Out<Page> {
    listing(&caller, &list, at.version, "", at.pagina.unwrap_or(1).max(1))
}

async fn search(
    caller: Caller,
    Path(list): Path<String>,
    Form(_, form): Form<Search>,
) -> Out<Page> {
    listing(&caller, &list, form.version, form.q.as_str(), 1)
}

fn listing(
    caller: &Caller,
    list: &str,
    version: Option<i64>,
    query: &str,
    page: usize,
) -> Out<Page> {
    let (frame, found) = caller.read(|tx| {
        let frame = Frame::open(tx, list)?;
        let shown = version.unwrap_or(frame.card.content_version);
        let hidden = frame.purged || frame.expired() || shown == 0;
        let size = if query.is_empty() { PAGE } else { FOUND };
        let found =
            if hidden { None } else { Some(search::by_name(tx, list, shown, query, page, size)?) };
        Ok((frame, found))
    })?;
    let older = version.filter(|version| *version != frame.card.content_version);
    let manages = caller.can("private_list:manage");
    let edits = manages && frame.open_to_changes() && older.is_none();
    let body = html! {
        @if let Some(number) = older {
            (ui::notice(Tone::Info, &format!("Estás viendo la versión {number}"), html! {
                "La lista cambió después. " a href=(frame.href("")) { "Ver la versión de hoy" }
            }))
        }
        @match &found {
            Some((entries, total)) => (table(&frame, entries, *total, (version, query, page), edits)),
            None if frame.card.content_version == 0 && frame.open_to_changes() => (nothing(&frame, manages)),
            None => {}
        }
        @if found.is_some() && manages { (downloads(&frame, version)) }
    };
    let actions = html! {
        @if edits && frame.card.content_version > 0 {
            (ui::main_btn(&frame.href("importar"), "Importar un archivo"))
            (ui::btn(&frame.href("entradas/nueva"), "Agregar una entrada"))
        }
    };
    Ok(frame.page(body).actions(actions))
}

fn nothing(frame: &Frame, manages: bool) -> Html {
    if !manages {
        return ui::empty(
            "La lista está vacía",
            "Quien la administra todavía no le ha agregado entradas.",
            html! {},
        );
    }
    ui::empty(
        "Agrega las primeras empresas",
        html! {
            "Trae un archivo de Excel o CSV con una fila por empresa. Basta con el nombre y la categoría, y con el NIT la comparación es más segura. "
            a href="/lists/modelo.xlsx" download { "Descargar un modelo de Excel" } "."
        },
        html! {
            (ui::main_btn(&frame.href("importar"), "Importar un archivo"))
            (ui::btn(&frame.href("entradas/nueva"), "Agregar una entrada"))
        },
    )
}

fn table(
    frame: &Frame,
    entries: &[Entry],
    total: i64,
    (version, query, page): (Option<i64>, &str, usize),
    edits: bool,
) -> Html {
    let pages = usize::try_from(total).unwrap_or(0).div_ceil(PAGE);
    let at = version.map(|version| format!("?version={version}")).unwrap_or_default();
    html! {
        form.filters method="post" action=(frame.href("")) role="search" {
            @if let Some(version) = version { (ui::hidden("version", version)) }
            div.wide { (ui::search("q", "Buscar en la lista").value(query).max(120).placeholder("Nombre o al menos tres dígitos del NIT")) }
            button.btn type="submit" { "Buscar" }
            @if !query.is_empty() { a.btn.quiet href={ (frame.href("")) (at) } { "Quitar la búsqueda" } }
        }
        @if entries.is_empty() {
            (ui::empty(
                if query.is_empty() { "Esta versión no tiene entradas" } else { "Nadie coincide con esa búsqueda" },
                if query.is_empty() { "Las que tenía salieron de la lista." } else { "Prueba con una parte del nombre o con otros dígitos del NIT." },
                html! {},
            ))
        } @else {
            p.muted aria-live="polite" {
                (super::entries(total))
                @if !query.is_empty() && total > entries.len() as i64 { ". Se muestran las primeras " (entries.len()) ", escribe más para encontrar las demás" }
            }
            (ui::table(["Nombre", "NIT", "Categoría", "Vigente hasta"]).caption("Entradas de la lista").rows(
                entries.iter().filter_map(|entry| {
                    let content = entry.content.as_ref()?;
                    let aliases: Vec<_> = content.aliases.iter().map(ToString::to_string).collect();
                    Some(vec![
                        ui::cell(html! {
                            a href={ (frame.href(&format!("entradas/{}", entry.entry_id))) (at) } { (content.primary_name) }
                            @if !aliases.is_empty() { small { "También " (aliases.join(", ")) } }
                        }),
                        ui::cell(nit(content.identifier.as_ref())),
                        ui::cell(html! { (content.category) }),
                        ui::cell(until(content.valid_until)),
                    ])
                }),
            ))
            @if query.is_empty() { (ui::pager_for(page, pages)) }
        }
        @if edits && !query.is_empty() && entries.is_empty() {
            (ui::btn(&frame.href("entradas/nueva"), "Agregar una entrada"))
        }
    }
}

/// The NIT the way people write it, or that there is none.
pub(super) fn nit(nit: Option<&EntryNit>) -> Html {
    match nit {
        Some(nit) => html! { span.num { (traza_kit::nit::display(&nit.value)) } },
        None => html! { span.muted { "Sin NIT" } },
    }
}

pub(super) fn until(day: Option<chrono::NaiveDate>) -> Html {
    match day {
        Some(day) if day < time::today() => html! { "Venció el " (time::date(day)) },
        Some(day) => html! { (time::date(day)) },
        None => html! { span.muted { "Sin fecha" } },
    }
}

fn downloads(frame: &Frame, version: Option<i64>) -> Html {
    let button = |format: Format, text: &str| {
        html! {
            form method="post" action=(frame.href("descargar")) data-native {
                (ui::hidden("format", format))
                @if let Some(version) = version { (ui::hidden("version", version)) }
                button.btn.small type="submit" { (text) }
            }
        }
    };
    ui::more(
        "Descargar la lista",
        html! {
            p.muted { "El archivo trae también las notas privadas. Queda registrado quién lo descargó y cuándo." }
            div.row { (button(Format::Excel, "Descargar en Excel")) (button(Format::Csv, "Descargar en CSV")) }
        },
    )
}

async fn download(
    caller: Caller,
    Path(list): Path<String>,
    Form(_, form): Form<Download>,
) -> Out<Response> {
    let csv = form.format == Format::Csv;
    let (name, bytes) = caller.write(|tx| {
        if csv {
            let file = transfer::export(tx, &list, form.version)?;
            // Excel only recognizes the accents of a CSV with this mark.
            return Ok((file.filename, format!("\u{feff}{}", file.csv).into_bytes()));
        }
        transfer::export_workbook(tx, &list, form.version)
    })?;
    Ok(attachment(&name, if csv { "text/csv; charset=utf-8" } else { EXCEL }, bytes))
}

const EXCEL: &str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";

fn attachment(name: &str, media_type: &'static str, bytes: Vec<u8>) -> Response {
    let place = format!("attachment; filename=\"{name}\"");
    ([(header::CONTENT_TYPE, media_type.to_owned()), (header::CONTENT_DISPOSITION, place)], bytes)
        .into_response()
}

/// An empty file with the names of the columns.
async fn model(caller: Caller) -> Out<Response> {
    caller.require("private_list:manage")?;
    let names =
        ["NIT", "Nombre", "Otros nombres", "Categoría", "Nota", "Referencia", "Vigente hasta"];
    let widths = [16, 38, 34, 28, 38, 20, 16];
    let file = tabular::workbook("Lista propia", &widths, &[names.map(str::to_owned).to_vec()])?;
    Ok(attachment("modelo-lista-propia.xlsx", EXCEL, file))
}
