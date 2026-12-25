//! Excel workbooks, current and old. Each one is measured before it is opened, because a small
//! file can ask for gigabytes of memory.

use std::io::{Cursor, Read};

use calamine::{
    Data, DataRef, Dimensions, ExcelDateTime, Reader, Sheet, SheetType, SheetVisible, Xls, Xlsx,
};
use traza_kit::{Error, Result};

use super::{Collector, Row, Table, too_large};

/// What a workbook may take once it is unpacked.
const MAX_UNPACKED: u64 = 150 * 1024 * 1024;
const MAX_PARTS: usize = 4_000;
/// Cells an old workbook may span between its first and last corners.
const MAX_SPAN: u64 = 4_000_000;

/// `.xlsx` and `.xlsm`.
pub fn modern(bytes: &[u8], wanted: Option<&str>) -> Result<Table> {
    measure(bytes)?;
    let mut book: Xlsx<_> = Xlsx::new(Cursor::new(bytes)).map_err(unreadable)?;
    let names = visible(book.sheets_metadata());
    let mut table = Table::default();
    for name in choose(&names, wanted)? {
        if table.sheet.is_some() {
            if written(&mut book, &name)? {
                table.others.push(name);
            }
            continue;
        }
        let mut notes = Vec::new();
        let mut rows = sheet(&mut book, &name, &mut notes)?;
        fill_down(&mut rows, &book.merge_cells_by_sheet_name(&name).map_err(unreadable)?);
        if rows.len() > 1 || (wanted.is_some() && !rows.is_empty()) {
            (table.rows, table.notes, table.sheet) = (rows, notes, Some(name));
        }
    }
    Ok(table)
}

fn sheet(book: &mut Xlsx<Cursor<&[u8]>>, name: &str, notes: &mut Vec<String>) -> Result<Vec<Row>> {
    let mut reader = book.worksheet_cells_reader(name).map_err(unreadable)?;
    let mut rows = Collector::new();
    let (mut formulas, mut faults) = (false, 0);
    while let Some(cell) = reader.next_cell_with_formula_metadata().map_err(unreadable)? {
        formulas |= cell.formula.is_some();
        faults += usize::from(matches!(cell.value, DataRef::Error(_)));
        let (row, column) = cell.pos;
        rows.cell(row as usize + 1, column as usize, &text(&Data::from(cell.value)))?;
    }
    remark(notes, formulas, faults);
    Ok(rows.finish(notes))
}

fn written(book: &mut Xlsx<Cursor<&[u8]>>, name: &str) -> Result<bool> {
    let mut reader = book.worksheet_cells_reader(name).map_err(unreadable)?;
    while let Some(cell) = reader.next_cell().map_err(unreadable)? {
        if *cell.get_value() != DataRef::Empty {
            return Ok(true);
        }
    }
    Ok(false)
}

/// Unpacks every part without keeping it: declared sizes can lie.
fn measure(bytes: &[u8]) -> Result<()> {
    let mut archive = zip::ZipArchive::new(Cursor::new(bytes)).map_err(unreadable)?;
    if archive.index_for_name("xl/workbook.xml").is_none() {
        return Err(Error::invalid(
            "SPREADSHEET_KIND",
            "Ese archivo no es un libro de Excel. Guárdalo como .xlsx o CSV y vuelve a subirlo.",
        ));
    }
    let heavy = || too_large("El libro de Excel es demasiado grande. Deja solo la hoja que usas.");
    if archive.len() > MAX_PARTS {
        return Err(heavy());
    }
    let mut left = MAX_UNPACKED;
    for at in 0..archive.len() {
        let part = archive.by_index(at).map_err(unreadable)?;
        let read = std::io::copy(&mut part.take(left + 1), &mut std::io::sink());
        left = left.checked_sub(read.map_err(unreadable)?).ok_or_else(heavy)?;
    }
    Ok(())
}

/// `.xls`, from Excel 97 to 2003 and from many accounting programs.
pub fn legacy(bytes: &[u8], wanted: Option<&str>) -> Result<Table> {
    span(&workbook(bytes)?)?;
    let mut book: Xls<_> = Xls::new(Cursor::new(bytes)).map_err(unreadable)?;
    let names = visible(book.sheets_metadata());
    let mut table = Table::default();
    for name in choose(&names, wanted)? {
        let range = book.worksheet_range(&name).map_err(unreadable)?;
        if table.sheet.is_some() {
            if range.used_cells().next().is_some() {
                table.others.push(name);
            }
            continue;
        }
        let (top, left) = range.start().unwrap_or_default();
        let (mut rows, mut faults) = (Collector::new(), 0);
        for (row, column, value) in range.used_cells() {
            faults += usize::from(matches!(value, Data::Error(_)));
            rows.cell(top as usize + row + 1, left as usize + column, &text(value))?;
        }
        let formulas = book.worksheet_formula(&name).map_err(unreadable)?;
        let mut notes = Vec::new();
        remark(&mut notes, formulas.used_cells().next().is_some(), faults);
        let mut rows = rows.finish(&mut notes);
        fill_down(&mut rows, &book.merge_cells_by_sheet_name(&name).map_err(unreadable)?);
        if rows.len() > 1 || (wanted.is_some() && !rows.is_empty()) {
            (table.rows, table.notes, table.sheet) = (rows, notes, Some(name));
        }
    }
    Ok(table)
}

fn workbook(bytes: &[u8]) -> Result<Vec<u8>> {
    let mut file = cfb::CompoundFile::open(Cursor::new(bytes)).map_err(unreadable)?;
    if file.exists("/EncryptedPackage") {
        return Err(locked());
    }
    let name = if file.is_stream("/Workbook") { "/Workbook" } else { "/Book" };
    if !file.is_stream(name) {
        return Err(Error::invalid(
            "SPREADSHEET_KIND",
            "Ese archivo no es un libro de Excel. Guárdalo como .xlsx o CSV y vuelve a subirlo.",
        ));
    }
    let mut stream = Vec::new();
    file.open_stream(name).map_err(unreadable)?.read_to_end(&mut stream).map_err(unreadable)?;
    Ok(stream)
}

/// Two cells at opposite corners make the reader reserve every cell between them.
fn span(stream: &[u8]) -> Result<()> {
    let word = |at: usize| stream.get(at..at + 2).map_or(0, |b| u16::from_le_bytes([b[0], b[1]]));
    let (mut total, mut rows, mut columns, mut at) = (0_u64, 0_u64, 0_u64, 0_usize);
    while at + 4 <= stream.len() {
        let (kind, length) = (word(at), usize::from(word(at + 2)));
        match kind {
            // A new sheet begins.
            0x0809 | 0x0409 | 0x0209 | 0x0009 => {
                total += rows * columns;
                (rows, columns) = (0, 0);
            }
            0x002f => return Err(locked()),
            0x0006 | 0x00bd | 0x00be | 0x00d6 | 0x00fd | 0x0201..=0x0205 | 0x027e => {
                let last = if matches!(kind, 0x00bd | 0x00be) { at + 2 + length } else { at + 6 };
                rows = rows.max(u64::from(word(at + 4)) + 1);
                columns = columns.max(u64::from(word(last)) + 1);
            }
            _ => {}
        }
        at += 4 + length;
    }
    if total + rows * columns > MAX_SPAN {
        return Err(too_large(
            "El libro de Excel es demasiado grande. Deja solo la hoja que usas.",
        ));
    }
    Ok(())
}

fn visible(sheets: &[Sheet]) -> Vec<String> {
    let sheets = || sheets.iter().filter(|sheet| sheet.typ == SheetType::WorkSheet);
    let shown = || sheets().filter(|sheet| sheet.visible == SheetVisible::Visible);
    let names = |list: &mut dyn Iterator<Item = &Sheet>| list.map(|s| s.name.clone()).collect();
    if shown().next().is_some() { names(&mut shown()) } else { names(&mut sheets()) }
}

/// The sheets in the order they are tried: the one asked for goes first.
fn choose(names: &[String], wanted: Option<&str>) -> Result<Vec<String>> {
    let Some(wanted) = wanted else { return Ok(names.to_vec()) };
    let at = names.iter().position(|name| super::key(name) == super::key(wanted));
    let Some(at) = at else {
        let list = names.join(", ");
        return Err(Error::invalid(
            "SPREADSHEET_SHEET_MISSING",
            format!("El archivo no tiene una hoja llamada {wanted}. Tiene estas: {list}."),
        ));
    };
    let mut order = names.to_vec();
    let first = order.remove(at);
    order.insert(0, first);
    Ok(order)
}

/// A cell merged over several rows applies to all of them, but only the first one has it.
fn fill_down(rows: &mut [Row], merged: &[Dimensions]) {
    for area in merged.iter().filter(|area| area.end.0 > area.start.0) {
        let (first, last) = (area.start.0 as usize + 1, area.end.0 as usize + 1);
        let column = area.start.1 as usize;
        let value = rows
            .iter()
            .find(|row| row.number == first)
            .and_then(|row| row.cells.get(column).cloned())
            .unwrap_or_default();
        if value.is_empty() {
            continue;
        }
        for row in rows.iter_mut().filter(|row| row.number > first && row.number <= last) {
            row.cells.resize(row.cells.len().max(column + 1), String::new());
            row.cells[column].clone_from(&value);
        }
    }
}

fn remark(notes: &mut Vec<String>, formulas: bool, faults: usize) {
    if formulas {
        notes.push("Las celdas con fórmulas traen el último resultado que guardó Excel.".into());
    }
    match faults {
        0 => {}
        1 => notes.push("Una celda tenía un error de Excel y quedó vacía.".into()),
        n => notes.push(format!("{n} celdas tenían un error de Excel y quedaron vacías.")),
    }
}

fn text(value: &Data) -> String {
    match value {
        Data::Empty | Data::Error(_) => String::new(),
        Data::String(text) | Data::DurationIso(text) => text.clone(),
        Data::Int(number) => number.to_string(),
        Data::Float(number) => plain(*number),
        Data::Bool(value) => if *value { "VERDADERO" } else { "FALSO" }.into(),
        Data::DateTime(value) => moment(value),
        Data::DateTimeIso(text) => text.strip_suffix("T00:00:00").unwrap_or(text).to_owned(),
    }
}

/// Fifteen significant digits, which is what a spreadsheet shows. Never `9.001E+08`.
fn plain(number: f64) -> String {
    let rounded: f64 = format!("{number:.14e}").parse().unwrap_or(number);
    format!("{rounded}")
}

fn moment(value: &ExcelDateTime) -> String {
    match value.as_datetime().filter(|_| value.is_datetime()) {
        Some(moment) if moment.time() == chrono::NaiveTime::MIN => {
            moment.format("%Y-%m-%d").to_string()
        }
        Some(moment) => moment.format("%Y-%m-%d %H:%M").to_string(),
        None => plain(value.as_f64()),
    }
}

fn locked() -> Error {
    Error::invalid(
        "SPREADSHEET_LOCKED",
        "El archivo tiene contraseña. Quítasela en Excel y vuelve a subirlo.",
    )
}

/// The cause may quote what is written in the file, so it stays out of the error.
fn unreadable(_: impl std::error::Error) -> Error {
    Error::invalid(
        "SPREADSHEET_UNREADABLE",
        "No se pudo leer el archivo. Ábrelo en Excel, guárdalo de nuevo como .xlsx y súbelo.",
    )
}
