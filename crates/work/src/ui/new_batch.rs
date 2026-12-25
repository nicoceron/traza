//! The companies that somebody wants to review at once: written, pasted or in a file.

use serde::Deserialize;
use tokio::sync::Semaphore;
use traza_cases::{Cases, policy::Policy};
use traza_db::Tx;
use traza_kit::{Digest, Error, Result, Str, choice, fmt, time, unchecked};
use traza_reports::tabular;
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, Upload, axum,
    axum::{extract::DefaultBodyLimit, response::IntoResponse as _},
    html, options, redirect, redirect_with,
    ui::{self, Choice, Field},
};

use super::{BATCHES, inner, review};
use crate::{
    batch::{
        intake::{Written, automatic, lines, plan, sized},
        sheet::{Column, Sheet},
        start::{self, Order, Outcome},
    },
    store::WRITE,
    watch::Pace,
};

pub const NEW: &str = "/work/lotes/nuevo";
pub const REVIEW: &str = "/work/lotes/revisar";

/// Files that are read at the same time. The rest wait their turn.
static READERS: Semaphore = Semaphore::const_new(2);

const FILE_LIMIT: usize = tabular::MAX_BYTES + 256 * 1024;
/// The texts travel back and forth as a form, where an accent takes six bytes.
const TEXT_LIMIT: usize = 3 * 1024 * 1024;

pub fn routes() -> Routes {
    let new = axum::routing::get(choose).post(read).layer(DefaultBodyLimit::max(FILE_LIMIT));
    let review = axum::routing::get(from_start).post(again);
    Routes::new().route(NEW, new).route(REVIEW, review.layer(DefaultBodyLimit::max(TEXT_LIMIT)))
}

choice! {
    pub enum Action { Review = "revisar" => "Volver a revisar", Start = "empezar" => "Empezar" }
}

/// Everything that somebody has said so far. The page carries it from one step to the next, and
/// nothing is saved until they start.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Asked {
    /// What they wrote in the first step.
    companies: String,
    /// Columns of their file, while they choose one.
    columns: Option<String>,
    column: Option<usize>,
    pub file: Str<0, 200>,
    #[serde(rename = "row[]")]
    rows: Vec<String>,
    /// Company chosen for each row among the ones with that name.
    #[serde(rename = "chosen[]")]
    chosen: Vec<String>,
    #[serde(rename = "note[]")]
    pub notes: Vec<Str<0, 300>>,
    pub title: Option<Str<1, 140>>,
    pub relationship: Str<0, 300>,
    pub activity: Str<0, 300>,
    pub policy: Option<String>,
    pub pace: Option<Pace>,
    seen: Option<Digest>,
    leave_out: bool,
    action: Option<Action>,
}
unchecked!(Asked);

impl Asked {
    fn add(&mut self, column: Column, field: &str) -> Result<()> {
        sized(self.rows.len() + column.count, field)?;
        self.notes.extend(column.notes().iter().map(Str::clip));
        self.rows.extend(column.texts);
        Ok(())
    }

    /// The column that somebody chose.
    fn choose(&mut self) -> Result<()> {
        let Some(columns) = self.columns.take() else { return Ok(()) };
        let columns: Vec<Column> = serde_json::from_str(&columns)?;
        let chosen = self.column.and_then(|at| columns.into_iter().nth(at));
        let missing = || Error::validation(Some("column".into()), "BATCH_MAPPING_INVALID");
        self.add(chosen.ok_or_else(missing)?, "column")
    }

    /// The rows that still say something. Whoever erases one does not want it.
    fn written(&self) -> Vec<Written> {
        let chosen = self.chosen.iter().map(String::as_str).chain(std::iter::repeat(""));
        let rows = self.rows.iter().zip(chosen).filter(|(text, _)| !text.trim().is_empty());
        rows.map(|(text, chosen)| Written {
            text: text.trim().to_owned(),
            chosen: Some(chosen.to_owned()).filter(|nit| !nit.is_empty()),
        })
        .collect()
    }

    pub fn title(&self) -> String {
        let usual = || format!("Revisión del {}", time::date(time::today()));
        self.title.as_ref().map_or_else(usual, ToString::to_string)
    }

    /// What goes on to the next step without being asked again.
    fn hidden(&self) -> Html {
        html! {
            @for row in &self.rows { (ui::hidden("row[]", row)) (ui::hidden("chosen[]", "")) }
            @for note in &self.notes { (ui::hidden("note[]", note)) }
            (ui::hidden("file", &self.file))
            (ui::hidden("title", self.title()))
            (ui::hidden("relationship", &self.relationship))
            (ui::hidden("activity", &self.activity))
            @if let Some(policy) = &self.policy { (ui::hidden("policy", policy)) }
            @if let Some(pace) = self.pace { (ui::hidden("pace", pace)) }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    /// How often to read their lists again, for whoever comes to watch companies.
    vigilar: Option<Pace>,
}
unchecked!(Wanted);

fn allowed(caller: &Caller) -> Result<()> {
    caller.require("case:create")?;
    caller.require(WRITE)
}

/// Published policies with something that Traza can look up by itself.
fn policies(tx: &Tx, caller: &Caller) -> Result<Vec<Policy>> {
    let mut policies = caller.get::<Cases>().policies(tx, true, "", 100)?.items;
    policies.retain(automatic);
    Ok(policies)
}

/// The terms of a review, for its first page and for the last one.
pub fn terms(form: &Asked, policies: &[Policy]) -> [Html; 2] {
    let choices = policies.iter().map(|policy| {
        let name = format!("{}, versión {}", policy.content.name, policy.revision);
        Choice::new(policy.binding(), name)
    });
    let long = |field: Field| field.optional().max(300);
    [
        html! {
            @if !policies.is_empty() {
                (ui::select("policy", "Política", choices.collect()).optional().placeholder("Cada caso con la suya").maybe(form.policy.as_ref())
                    .hint("Sin una política, las empresas que no tienen caso se comparan con todas las listas oficiales."))
            }
            (ui::select("pace", "Volver a leer sus listas", options!(Pace)).optional().placeholder("No, solo esta vez").maybe(form.pace)
                .hint("Si algo cambia, aparece en Cambios."))
        },
        html! {
            (ui::text("title", "Nombre de la revisión").value(form.title()).max(140))
            (long(ui::text("relationship", "Qué relación tendrán con ustedes").value(&form.relationship).placeholder("Proveedor")))
            (long(ui::text("activity", "Para qué actividad").value(&form.activity).placeholder("Suministro de papelería")))
        },
    ]
}

async fn choose(caller: Caller, Query(wanted): Query<Wanted>) -> Out<Page> {
    allowed(&caller)?;
    let form = Asked { pace: wanted.vigilar, ..Asked::default() };
    let policies = caller.read(|tx| policies(tx, &caller))?;
    let [main, more] = terms(&form, &policies);
    Ok(inner("Revisar varias empresas", BATCHES)
        .lead("Traza las busca en los directorios públicos, abre un caso para cada una y dice en qué listas oficiales aparecen.")
        .body(html! {
            form.fields.narrow method="post" action=(NEW) enctype="multipart/form-data" data-return {
                input type="hidden" name="_key" value=(traza_db::Key::random().as_str());
                (ui::textarea("companies", "Empresas").optional().hint("Una por línea, con su NIT o su nombre. También puedes pegar celdas de una hoja de cálculo."))
                (ui::file("file", "Archivo de Excel o CSV", ".xlsx,.xlsm,.xls,.csv,.txt,.tsv").optional().hint("Hasta 5 MB y 200 empresas."))
                (main)
                (ui::more("Nombre de la revisión y datos de los casos nuevos", html! { div.fields { (more) } }))
                (ui::submit("Ver qué pasaría con cada una"))
            }
        }))
}

/// Reads a table away from the threads that answer other requests.
async fn sheet(bytes: Vec<u8>, name: String) -> Result<Sheet> {
    let _turn = READERS.acquire().await.map_err(Error::internal)?;
    let read = move || Ok(Sheet::new(&tabular::read_sheet(&bytes, &name, None)?));
    tokio::task::spawn_blocking(read).await.map_err(Error::internal)?
}

async fn read(caller: Caller, upload: Upload) -> Out<Page> {
    allowed(&caller)?;
    let mut form: Asked = upload.form()?;
    let written = std::mem::take(&mut form.companies);
    let table = match upload.file("file") {
        Ok(file) => {
            form.file = Str::clip(&file.file_name);
            Some(("file", sheet(file.bytes.to_vec(), file.file_name.clone()).await))
        }
        Err(_) => None,
    };
    let (text, table) = match table {
        // Cells copied from a spreadsheet arrive as a table.
        None if written.contains('\t') => {
            let pasted = sheet(written.into_bytes(), "celdas.tsv".into()).await;
            (String::new(), Some(("companies", pasted)))
        }
        table => (written, table),
    };
    let lines = Column::new("", lines(&text));
    if table.is_none() || lines.count > 0 {
        form.add(lines, "companies")?;
    }
    if let Some((field, sheet)) = table {
        let sheet = sheet.map_err(|error| error.on(field))?;
        let Some(column) = sheet.sure() else { return Ok(columns(&form, &sheet)) };
        form.add(sheet.column(column), field)?;
    }
    show(&caller, &form, None).await
}

/// Asks which column has the companies.
fn columns(form: &Asked, sheet: &Sheet) -> Page {
    let columns = sheet.columns();
    let choices: Vec<Choice> = columns
        .iter()
        .enumerate()
        .map(|(at, column)| {
            let samples = column.texts.iter().take(3).map(String::as_str).collect::<Vec<_>>();
            Choice::new(at.to_string(), &column.header).hint(samples.join(", "))
        })
        .collect();
    let best = sheet.best().to_string();
    inner("Qué columna tiene las empresas", BATCHES)
        .crumb(NEW, "Revisar varias")
        .lead(html! {
            "Elige la que tiene el NIT o el nombre."
            @if !form.file.is_empty() { " Esto es lo que dice " (form.file) "." }
        })
        .body(html! {
            form.fields.narrow method="post" action=(REVIEW) data-return {
                (form.hidden())
                (ui::hidden("columns", serde_json::to_string(&columns).unwrap_or_default()))
                (ui::radios("column", "Columna", &choices, &best))
                (ui::submit("Seguir con esta columna"))
            }
        })
}

/// Somebody who comes by the address has not chosen anything yet.
async fn from_start() -> Response {
    redirect(NEW)
}

async fn again(caller: Caller, Form(key, mut form): Form<Asked>) -> Out<Response> {
    allowed(&caller)?;
    form.choose()?;
    let rows = form.written();
    sized(rows.len(), "companies")?;
    let Some(seen) = form.seen.take().filter(|_| form.action == Some(Action::Start)) else {
        return Ok(show(&caller, &form, None).await?.into_response());
    };
    let order = Order {
        title: Str::clip(form.title()),
        relationship: form.relationship.clone(),
        activity: form.activity.clone(),
        watch: form.pace,
        file: Some(form.file.to_string()).filter(|file| !file.is_empty()),
        policy: chosen(&caller, &form)?,
        rows,
        leave_out: form.leave_out,
    };
    Ok(match start::start(&caller, &order, &seen, &key).await? {
        Outcome::Changed(plan) => show(&caller, &form, Some(plan)).await?.into_response(),
        Outcome::Started(batches) => match &batches[..] {
            [batch] => redirect(format!("/work/lotes/{batch}")),
            many => {
                let parts = fmt::count(many.len() as i64, "revisión", "revisiones");
                redirect_with("/work/lotes", format!("La lista quedó en {parts} que ya empezaron"))
            }
        },
    })
}

/// The policy that somebody chose, as it is published today.
fn chosen(caller: &Caller, form: &Asked) -> Result<Option<Policy>> {
    let Some(binding) = &form.policy else { return Ok(None) };
    let mut policies = caller.read(|tx| policies(tx, caller))?.into_iter();
    let found = policies.find(|policy| policy.binding() == *binding);
    let missing = || {
        let text = "Esa política ya no está publicada. Elige otra.";
        Error::conflict("POLICY_SELECTION_MISMATCH", text).on("policy")
    };
    found.ok_or_else(missing).map(Some)
}

/// What Traza would do with every row. `changed` is the plan of somebody who had already seen
/// another one.
async fn show(
    caller: &Caller,
    form: &Asked,
    changed: Option<crate::batch::intake::Plan>,
) -> Out<Page> {
    let moved = changed.is_some();
    let plan = match changed {
        Some(plan) => plan,
        None => plan(caller, &form.written(), chosen(caller, form)?.as_ref()).await?,
    };
    let policies = caller.read(|tx| policies(tx, caller))?;
    Ok(review::page(caller, form, &plan, &policies, moved)?)
}
