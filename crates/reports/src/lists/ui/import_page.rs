//! The review of a file before it is imported.

use traza_kit::{error::explain, fmt};
use traza_web::{
    Html, Page, html, options,
    ui::{self, Table, Tone},
};

use super::{
    Frame,
    entries::nit,
    import::{Action, Review},
};
use crate::lists::{
    intake::{Plan, Planned, RowAction},
    model::{EntryContent, Field, Mode},
};

const SHOWN: usize = 200;

pub fn review(frame: &Frame, form: &Review, plan: &Plan, moved: bool) -> Page {
    let preview = &plan.preview;
    let counts = &preview.counts;
    let missing_name = preview.blockers.contains(&"PRIMARY_NAME_UNMAPPED");
    let rows = fmt::count(preview.rows_total as i64, "fila", "filas");
    let lead = if form.file.is_empty() { rows } else { format!("{}, {rows}", form.file) };
    frame.inner("Revisa antes de importar").crumb(frame.href("importar"), "Importar").lead(lead).body(html! {
        @if moved {
            (ui::notice(Tone::Review, "Esto es lo que se importaría ahora", html! {
                "Algo cambió después de la última vista previa. Mírala de nuevo y confirma."
            }))
        }
        @if !form.notes.is_empty() {
            (ui::notice(Tone::Info, "Al leer el archivo", html! { ul { @for note in &form.notes { li { (note) } } } }))
        }
        form.fields method="post" action=(frame.href("importar/revisar")) {
            input type="hidden" name="_key" value=(traza_db::Key::random().as_str());
            (ui::hidden("version", form.version))
            (ui::hidden("text", &form.text))
            (ui::hidden("file", &form.file))
            (ui::hidden("preview", &preview.preview_sha256))
            @for note in &form.notes { (ui::hidden("note[]", note)) }
            (columns(form, plan))
            @if missing_name {
                (ui::note(Tone::Warn, "Falta el nombre", html! { "Di cuál columna tiene el nombre o la razón social y actualiza la vista previa." }))
            } @else {
                section {
                    h2 { "Qué pasaría" }
                    (ui::figures([
                        (fmt::int(counts.new as i64), "Entran"),
                        (fmt::int(counts.update as i64), "Cambian"),
                        (fmt::int(counts.unchanged as i64), "Quedan igual"),
                        (fmt::int(counts.error as i64), "Con problemas"),
                        (fmt::int(counts.remove as i64), "Salen"),
                    ].into_iter().filter(|(_, name)| form.mode == Mode::Replace || *name != "Salen")))
                }
                (problems(form, plan))
                (outcome(frame, plan))
                (confirm(form, plan))
            }
        }
    })
}

/// What each column holds, with what the file says in it, and how the file is read.
fn columns(form: &Review, plan: &Plan) -> Html {
    let preview = &plan.preview;
    let chosen = |at: usize| preview.mapping.get(at).copied().unwrap_or(Field::Ignore);
    let category = preview.mapping.contains(&Field::Category);
    html! {
        section {
            h2 { "Qué tiene cada columna" }
            (ui::table(["Columna", "Ejemplos", "Qué tiene"]).label("Qué tiene cada columna").rows(preview.columns.iter().map(|column| vec![
                ui::cell(html! { (column.header) }),
                ui::cell(html! { @for sample in &column.samples { div.muted { (sample) } } }),
                ui::cell(html! {
                    select name="column[]" aria-label={ "Qué tiene la columna " (column.header) } {
                        @for field in Field::ALL {
                            option value=(field) selected[chosen(column.index) == *field] { (field.label()) }
                        }
                    }
                }),
            ])))
            (ui::check("has_header", "La primera fila tiene los nombres de las columnas", form.has_header, None))
            @let field = ui::text("default_category", "Categoría para las filas que no traen una").maybe(form.default_category.as_ref()).max(80);
            @if category { (field.optional()) } @else { (field.optional().hint("Ninguna columna tiene la categoría. Escribe una para todas.")) }
            (ui::radios("mode", "Qué hacer con lo que ya está en la lista", &options!(Mode), form.mode.as_str()))
            div.row {
                button.btn type="submit" name="action" value=(Action::Review) formnovalidate { "Actualizar la vista previa" }
            }
        }
    }
}

fn says(codes: &[String]) -> Html {
    html! { @for code in codes { div { (explain(code).unwrap_or("No se pudo leer.")) } } }
}

/// Name and NIT as the file has them, to find the row.
fn written(row: &Planned) -> Html {
    html! {
        @if row.written.0.is_empty() { span.muted { "Sin nombre" } } @else { (row.written.0) }
        @if !row.written.1.is_empty() { small { (row.written.1) } }
    }
}

fn problems(form: &Review, plan: &Plan) -> Html {
    let wrong: Vec<_> = plan.rows.iter().filter(|row| row.action == RowAction::Error).collect();
    if wrong.is_empty() {
        return html! {};
    }
    html! {
        section {
            h2 { "Filas con problemas" }
            @if form.mode == Mode::Replace {
                p { "Para reemplazar toda la lista hay que corregirlas en el archivo y volver a subirlo." }
            }
            (ui::table(["Lo que dice", "Fila", "Problema"]).label("Filas con problemas").rows(wrong.iter().take(SHOWN).map(|row| vec![
                ui::cell(written(row)),
                ui::cell(html! { (row.row) }),
                ui::cell(html! {
                    (says(&row.errors))
                    @if !row.twins.is_empty() { div.muted { (twins(&row.twins)) } }
                }),
            ])))
            @if wrong.len() > SHOWN { p.muted { "Se muestran " (SHOWN) " de " (fmt::int(wrong.len() as i64)) "." } }
        }
    }
}

fn twins(rows: &[usize]) -> String {
    let shown: Vec<_> = rows.iter().take(5).map(ToString::to_string).collect();
    let more = if rows.len() > 5 { " y otras" } else { "" };
    let word = if rows.len() == 1 { "la fila" } else { "las filas" };
    format!("Está también en {word} {}{more}", shown.join(", "))
}

/// The rows that would be written, folded so the problems stay in view.
fn outcome(frame: &Frame, plan: &Plan) -> Html {
    let of =
        |action: RowAction| plan.rows.iter().filter(move |row| row.action == action).take(SHOWN);
    let folded = |count: usize, one: &str, many: &str, table: Table| {
        let title = fmt::count(count as i64, one, many);
        ui::more(
            &title,
            html! { (table.label(title.as_str())) @if count > SHOWN { p.muted { "Se muestran las primeras " (SHOWN) "." } } },
        )
    };
    let counts = &plan.preview.counts;
    html! {
        @if counts.new > 0 {
            (folded(counts.new, "fila que entra", "filas que entran", ui::table(["Nombre", "Fila", "NIT", "Avisos"]).rows(
                of(RowAction::New).filter_map(|row| {
                    let content = row.content.as_ref()?;
                    Some(vec![
                        ui::cell(html! { (content.primary_name) small { (content.category) } }),
                        ui::cell(html! { (row.row) }),
                        ui::cell(nit(content.identifier.as_ref())),
                        ui::cell(says(&row.notes)),
                    ])
                }),
            )))
        }
        @if counts.update > 0 {
            (folded(counts.update, "entrada que cambia", "entradas que cambian", ui::table(["Nombre", "Fila", "Qué cambia"]).rows(
                of(RowAction::Update).filter_map(|row| {
                    let (content, entry) = (row.content.as_ref()?, row.target.as_ref()?);
                    Some(vec![
                        ui::cell(html! { a href=(frame.href(&format!("entradas/{}", entry.entry_id))) target="_blank" { (content.primary_name) } }),
                        ui::cell(html! { (row.row) }),
                        ui::cell(html! { (differences(entry.content.as_ref()?, content)) }),
                    ])
                }),
            )))
        }
        @if counts.unchanged > 0 {
            (folded(counts.unchanged, "fila que no cambia nada", "filas que no cambian nada", ui::table(["Nombre", "Fila", "Por qué"]).rows(
                of(RowAction::Unchanged).filter_map(|row| {
                    let content = row.content.as_ref()?;
                    let repeated = row.notes.iter().any(|note| note == "ROW_REPEATED");
                    let why = if repeated { twins(&row.twins) } else { "La lista ya dice lo mismo".into() };
                    Some(vec![ui::cell(html! { (content.primary_name) }), ui::cell(html! { (row.row) }), why.into()])
                }),
            )))
        }
        @if !plan.removals.is_empty() {
            (folded(plan.removals.len(), "entrada que sale", "entradas que salen", ui::table(["Nombre", "NIT"]).caption("No están en el archivo, así que salen de la lista").rows(
                plan.removals.iter().take(SHOWN).filter_map(|entry| {
                    let content = entry.content.as_ref()?;
                    Some(vec![ui::cell(html! { (content.primary_name) }), ui::cell(nit(content.identifier.as_ref()))])
                }),
            )))
        }
    }
}

/// Names of what a row changes in an entry.
fn differences(old: &EntryContent, new: &EntryContent) -> String {
    let parts = [
        ("Nombre", old.primary_name != new.primary_name),
        ("NIT", old.identifier != new.identifier),
        ("Otros nombres", old.aliases != new.aliases),
        ("Categoría", old.category != new.category),
        ("Nota privada", old.private_note != new.private_note),
        ("Referencia", old.source_reference != new.source_reference),
        ("Vigencia", old.valid_until != new.valid_until),
    ];
    let changed: Vec<_> = parts.iter().filter(|part| part.1).map(|part| part.0).collect();
    changed.join(", ")
}

fn confirm(form: &Review, plan: &Plan) -> Html {
    let preview = &plan.preview;
    let counts = &preview.counts;
    let changes = (counts.new + counts.update + counts.remove) as i64;
    let what = if counts.new as i64 == changes {
        super::entries(changes)
    } else {
        fmt::count(changes, "cambio", "cambios")
    };
    if !plan.possible() {
        let codes: Vec<_> = preview.blockers.iter().map(ToString::to_string).collect();
        return ui::note(Tone::Warn, "Todavía no se puede importar", says(&codes));
    }
    let suggested = if form.file.is_empty() {
        "Importación de un archivo".to_owned()
    } else {
        format!("Importación de {}", form.file)
    };
    let reason = form.reason.as_ref().map(ToString::to_string).unwrap_or(suggested);
    html! {
        section {
            h2 { "Importar" }
            p { "La lista pasa a la versión " (preview.base_version + 1) " y queda con " (super::entries(preview.resulting_active_entries as i64)) "." }
            (ui::text("reason", "Por qué se importa").value(reason).max(1000).optional())
            @if counts.error > 0 {
                // Nobody leaves rows out without saying so, and the browser asks for it here.
                label.option {
                    input type="checkbox" name="skip_invalid_rows" value="true" required checked[form.skip_invalid_rows];
                    span {
                        "Dejar por fuera " (fmt::count(counts.error as i64, "fila con problemas", "filas con problemas"))
                        span.hint { "Puedes corregirlas en el archivo e importarlo otra vez. Lo que ya entró no se repite." }
                    }
                }
            }
            div.row {
                button.btn.main type="submit" name="action" value=(Action::Import) {
                    "Importar " (what)
                }
            }
        }
    }
}
