//! The accounts as files: every expense of a report, the municipalities side by side and the
//! contracts of a project.

use std::collections::HashMap;

use traza_access::plan::{self, Product};
use traza_kit::{Error, Result, text::slug};
use traza_market::{
    files::send,
    parts::{EXTRA, explained, within},
};
use traza_reports::tabular::{Cell, Sheet};
use traza_web::{Caller, Response};

use super::{Address, body::Subject};
use crate::{
    detail::Line,
    money::{Amounts, Budget},
    nation::Row,
    period::Cut,
    projects::{self, Project},
    sectors,
    words::{written, written_in},
};

/// Projects whose names a file asks for at once.
const NAMED: usize = 400;

fn amounts(amounts: &Amounts) -> [Cell; 3] {
    [amounts.committed, amounts.owed, amounts.paid].map(|value| Cell::number(Some(value)))
}

/// Every expense of the last level, so the sum of the file is the total of the report.
pub(super) async fn detail(
    caller: &Caller,
    subject: &Subject,
    address: &Address,
) -> Result<Response> {
    caller.read(|tx| plan::product(tx, Product::Place))?;
    let history = super::body::history(caller, subject).await.map_err(explained)?;
    let report = history.choose(address.anio, address.corte).ok_or_else(|| {
        Error::missing("SPENDING_NOT_FOUND", "La Contraloría no publica cuentas de esa entidad.")
    })?;
    let detail = super::body::detail(caller, subject, report).await.map_err(explained)?;
    let names = named(caller, &detail.lines).await;
    let (names, named) = names.map_or_else(Default::default, |(names, read)| (names, Some(read)));
    let columns = [
        "Entidad",
        "Código",
        "Año",
        "Hasta el mes",
        "Dependencia",
        "Presupuesto",
        "Cuenta",
        "Nombre de la cuenta",
        "Sector",
        "Código del producto",
        "Producto",
        "Fuente del dinero",
        "Proyecto",
        "Nombre del proyecto",
        "Comprometido en pesos",
        "Obligado en pesos",
        "Pagado en pesos",
    ];
    let name = subject.name(Some(&history));
    let town = subject.town().map(|place| place.name.as_str());
    let mut sheet = Sheet::new("Gastos", columns);
    for line in &detail.lines {
        let project = line.project.as_ref().and_then(|number| names.get(number));
        let mut row = vec![
            Cell::text(Some(&name)),
            Cell::text(Some(&subject.code)),
            Cell::number(Some(report.cut.year)),
            Cell::number(Some(report.cut.month)),
            Cell::text(line.section.as_deref().map(written)),
            Cell::text(Some(budget(line))),
            Cell::text(Some(&line.account)),
            Cell::text(Some(written(&line.name))),
            Cell::text(sector(line)),
            Cell::text(line.product.as_ref().map(|(code, _)| code)),
            Cell::text(line.product.as_ref().map(|(_, name)| written(name))),
            Cell::text(line.source.as_deref().map(written)),
            Cell::text(line.project.as_ref()),
            Cell::text(project.map(|project| written_in(&project.name, town))),
        ];
        row.extend(amounts(&line.amounts));
        sheet.rows.push(row);
    }
    let file = format!("gastos-{}-{}-{:02}", slug(&name), report.cut.year, report.cut.month);
    let evidence = [&detail.evidence].into_iter().chain(&named);
    send(caller, address.formato, &file, sheet, evidence)
}

fn sector(line: &Line) -> Option<String> {
    Some(sectors::name(sectors::of_product(&line.product.as_ref()?.0)?))
}

/// The budget in the words of the source, or in ours when it has none.
fn budget(line: &Line) -> String {
    line.term.as_deref().map_or_else(
        || {
            if line.budget == Budget::This {
                "Del año".into()
            } else {
                "De años anteriores".into()
            }
        },
        written,
    )
}

/// The names help to read the file, so it goes without them when they cannot be read.
async fn named(
    caller: &Caller,
    lines: &[Line],
) -> Option<(HashMap<String, Project>, traza_net::Evidence)> {
    let mut numbers: Vec<String> = lines.iter().filter_map(|line| line.project.clone()).collect();
    numbers.sort_unstable();
    numbers.dedup();
    numbers.truncate(NAMED);
    if numbers.is_empty() {
        return None;
    }
    let app = caller.app.clone();
    within(EXTRA, async move { projects::named(&app, &numbers).await }).await.ok()
}

/// Municipalities or departments at the same moment.
pub(super) fn places<'a>(cut: Cut, rows: impl IntoIterator<Item = &'a Row>) -> Sheet {
    let columns = [
        "Código DANE",
        "Lugar",
        "Departamento",
        "Año",
        "Hasta el mes",
        "Comprometido en pesos",
        "Obligado en pesos",
        "Pagado en pesos",
    ];
    let mut sheet = Sheet::new("Dinero público", columns);
    for row in rows {
        let mut cells = vec![
            Cell::text(Some(row.place.code)),
            Cell::text(Some(&row.place.name)),
            Cell::text(Some(&row.place.department().name)),
            Cell::number(Some(cut.year)),
            Cell::number(Some(cut.month)),
        ];
        cells.extend(amounts(&row.amounts));
        sheet.rows.push(cells);
    }
    sheet
}

/// Contracts of a project with companies.
pub(super) async fn contracts(
    caller: &Caller,
    number: &str,
    address: &Address,
) -> Result<Response> {
    caller.read(|tx| plan::product(tx, Product::Place))?;
    let (contracts, evidence) =
        projects::contracts(&caller.app, number).await.map_err(explained)?;
    let columns = [
        "Proyecto",
        "Contrato",
        "Empresa",
        "NIT de la empresa",
        "Objeto",
        "Valor en pesos",
        "Año",
        "Estado",
        "Enlace",
    ];
    let mut sheet = Sheet::new("Contratos", columns);
    sheet.rows.extend(contracts.iter().map(|contract| {
        vec![
            Cell::text(Some(number)),
            Cell::text(Some(&contract.reference)),
            Cell::text(Some(&contract.supplier)),
            Cell::text(Some(&contract.nit)),
            Cell::text(contract.object.as_deref().map(written)),
            Cell::number(contract.value),
            Cell::text(contract.year.as_ref()),
            Cell::text(contract.state.as_deref().map(written)),
            Cell::text(contract.url.as_ref()),
        ]
    }));
    send(caller, address.formato, &format!("contratos-del-proyecto-{number}"), sheet, [&evidence])
}
