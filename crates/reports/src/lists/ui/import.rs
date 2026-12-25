//! Bringing a file into a list: choose it, see what every row would do, then import. The file
//! is never kept. The page carries its rows as text until the person decides.

use serde::Deserialize;
use tokio::sync::Semaphore;
use traza_kit::{Digest, Error, List, Result, Str, choice, unchecked};
use traza_web::{
    Caller, Form, Out, Page, Path, Response, Routes, Upload, axum,
    axum::{extract::DefaultBodyLimit, response::IntoResponse as _, routing::post},
    html, ui,
};

use super::{Frame, back, import_page::review};
use crate::{
    lists::{
        intake::{ImportCommit, ImportOptions, suggested},
        model::{Category, Field, MAX_COLUMNS, Mode, Reason},
        prepare, transfer,
    },
    tabular::{self, strict::Delimiter},
};

/// Spreadsheets that are read at the same time. The rest wait their turn.
static READERS: Semaphore = Semaphore::const_new(2);

/// The rows travel back and forth as form text, where an accent takes six bytes.
const TEXT_LIMIT: usize = 3 * 1024 * 1024;
const FILE_LIMIT: usize = tabular::MAX_BYTES + 64 * 1024;

pub fn routes() -> Routes {
    Routes::new()
        .route(
            "/lists/{list}/importar",
            axum::routing::get(choose).post(read).layer(DefaultBodyLimit::max(FILE_LIMIT)),
        )
        .route(
            "/lists/{list}/importar/revisar",
            post(again).layer(DefaultBodyLimit::max(TEXT_LIMIT)),
        )
}

choice! {
    pub enum Action { Review = "revisar" => "Revisar", Import = "importar" => "Importar" }
}

/// Everything the review page needs to show itself again.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Review {
    pub version: i64,
    pub text: String,
    #[serde(default)]
    pub has_header: bool,
    #[serde(default, rename = "column[]")]
    pub columns: Vec<Field>,
    pub mode: Mode,
    pub default_category: Option<Category>,
    #[serde(default)]
    pub skip_invalid_rows: bool,
    pub preview: Option<Digest>,
    pub reason: Option<Reason>,
    /// Name of the file and what was noticed while reading it.
    #[serde(default)]
    pub file: Str<0, 200>,
    #[serde(default, rename = "note[]")]
    pub notes: Vec<Str<0, 1000>>,
    pub action: Option<Action>,
}
unchecked!(Review);

impl Review {
    fn options(&self) -> Result<ImportOptions> {
        let columns = List::<Field, MAX_COLUMNS>::new(self.columns.clone());
        let columns = columns.map_err(|_| {
            Error::validation(Some("column[]".into()), "PRIVATE_LIST_MAPPING_INVALID")
        })?;
        Ok(ImportOptions {
            expected_version: self.version,
            csv_text: self.text.clone(),
            delimiter: Delimiter::Comma,
            has_header: self.has_header,
            mapping: Some(columns).filter(|columns| !columns.is_empty()),
            mode: self.mode,
            default_category: self.default_category.clone(),
        })
    }
}

async fn choose(caller: Caller, Path(list): Path<String>) -> Out<Page> {
    caller.require("private_list:manage")?;
    let frame = caller.read(|tx| Frame::open(tx, &list))?;
    if !frame.open_to_changes() {
        // The list itself says why it cannot change any more.
        return Ok(frame.page(html! {}));
    }
    Ok(frame.inner("Importar un archivo").lead("Nada se guarda todavía. Primero ves qué pasaría con cada fila.").body(html! {
        div.split {
            (ui::form(&frame.href("importar"), html! {
                (ui::file("file", "Archivo de Excel o CSV", ".xlsx,.xlsm,.xls,.csv,.txt,.tsv").hint("Hasta 5 MB y 5.000 filas."))
                (ui::text("sheet", "Hoja").max(100).optional().hint("Si la dejas vacía se lee la primera hoja con datos."))
                (ui::submit("Revisar el archivo"))
            }))
            aside.stack {
                section {
                    h2 { "Cómo preparar el archivo" }
                    ul {
                        li { "Una fila por empresa o persona" }
                        li { "El nombre y la categoría son lo único obligatorio" }
                        li { "Separa los otros nombres con una barra vertical |" }
                        li { "Escribe las fechas como 31/12/2026" }
                        li { "Los títulos encima de la tabla no estorban" }
                    }
                    p { a href="/lists/modelo.xlsx" download { "Descargar un modelo de Excel" } }
                }
            }
        }
    }))
}

/// Reads the file away from the threads that answer other requests.
async fn table(upload: &Upload) -> Result<(tabular::Table, String)> {
    let file = upload.file("file")?;
    let (bytes, name) = (file.bytes.clone(), file.file_name.clone());
    let sheet = upload.text("sheet").map(|sheet| sheet.trim().to_owned());
    let _turn = READERS.acquire().await.map_err(Error::internal)?;
    let label = name.clone();
    let read = move || {
        let wanted = sheet.as_deref().filter(|sheet| !sheet.is_empty());
        tabular::read_sheet(&bytes, &name, wanted)
    };
    let table = tokio::task::spawn_blocking(read).await.map_err(Error::internal)?;
    Ok((table.map_err(|error| error.on("file"))?, label))
}

async fn read(caller: Caller, Path(list): Path<String>, upload: Upload) -> Out<Page> {
    caller.require("private_list:manage")?;
    let (table, name) = table(&upload).await?;
    let mut prepared = prepare(&table).map_err(|error| error.on("file"))?;
    if let (Some(sheet), false) = (&table.sheet, table.others.is_empty()) {
        prepared.notes.push(format!(
            "Se leyó la hoja {sheet}. El archivo también tiene {}. Para leer otra, elige de nuevo el archivo y escribe su nombre.",
            table.others.join(", ")
        ));
    }
    if prepared.has_header && prepared.first_row > 1 {
        prepared.notes.push(format!(
            "Los nombres de las columnas se tomaron de la fila {}. Lo que hay encima no se importa.",
            prepared.first_row
        ));
    }
    let (frame, form, plan) = caller.read(|tx| {
        let frame = Frame::open(tx, &list)?;
        let mut form = Review {
            version: frame.card.content_version,
            text: prepared.text,
            has_header: prepared.has_header,
            columns: Vec::new(),
            mode: Mode::Append,
            default_category: None,
            skip_invalid_rows: false,
            preview: None,
            reason: None,
            file: Str::clip(&name),
            notes: prepared.notes.iter().map(Str::clip).collect(),
            action: None,
        };
        // The suggested columns become the choice the person sees and can correct.
        form.columns = suggested(&form.options()?)?;
        let plan = transfer::plan(tx, &list, &form.options()?)?;
        Ok((frame, form, plan))
    })?;
    Ok(review(&frame, &form, &plan, false))
}

/// Shows the review again with other choices, or imports exactly what it showed.
async fn again(
    caller: Caller,
    Path(list): Path<String>,
    Form(key, mut form): Form<Review>,
) -> Out<Response> {
    // Browsers without script send line breaks their own way.
    form.text = form.text.replace("\r\n", "\n");
    let options = form.options()?;
    let (frame, plan) =
        caller.read(|tx| Ok((Frame::open(tx, &list)?, transfer::plan(tx, &list, &options)?)))?;
    let seen = form.preview.as_ref() == Some(&plan.preview.preview_sha256);
    let import = form.action == Some(Action::Import);
    if !import || !seen || !plan.possible() {
        return Ok(review(&frame, &form, &plan, import && !seen).into_response());
    }
    if !plan.preview.blockers.is_empty() && !form.skip_invalid_rows {
        let field = Some("skip_invalid_rows".into());
        return Err(Error::validation(field, "PRIVATE_LIST_ROWS_WITH_PROBLEMS").into());
    }
    let body = ImportCommit {
        expected_version: form.version,
        csv_text: form.text,
        delimiter: options.delimiter,
        has_header: form.has_header,
        mapping: options.mapping.unwrap_or_default(),
        mode: form.mode,
        default_category: form.default_category,
        skip_invalid_rows: form.skip_invalid_rows,
        preview_sha256: plan.preview.preview_sha256,
        reason: match form.reason {
            Some(reason) => reason,
            None => Reason::new("Importación de un archivo.").map_err(Error::internal)?,
        },
    };
    let done = caller.write(|tx| transfer::import(tx, &list, &body, &key))?;
    Ok(back(
        &list,
        "",
        format!(
            "Archivo importado. La lista queda con {}",
            super::entries(done.list.active_entries)
        ),
    ))
}
