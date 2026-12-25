//! The lists of the market as files: the rows that a page shows, all of them and not only those
//! of one of its pages, each with the table that it came from.

use traza_access::plan;
use traza_kit::{Result, fmt, text::capital, time};
use traza_net::{Evidence, Lake};
use traza_reports::tabular::{Cell, Format, Sheet};
use traza_web::{Caller, Html, Req, Response, html, ui};

use crate::{
    buyers::{
        announced::{Announced, Announcement},
        rhythm::{Due, Month, Rhythm},
        search::{Buyer, Buyers},
    },
    ciiu,
    companies::{Company, sellers::Seller},
    contracts::Contract,
    life::After,
    names::sentence,
    payments::{Board, Entry, Pace},
    places, portal,
    unspsc::Class,
};

/// Licence of every table that this slice reads. It asks whoever shares the rows to name it.
const LICENCE: &str = "CC BY-SA 4.0";

/// Rows that somebody without a plan has of a list with `count`, when it has more.
pub fn cut(count: usize) -> Option<usize> {
    plan::rows().filter(|free| count > *free)
}

/// Ways of taking the list in view away, with everything that its address asks for. It has `count`
/// rows.
pub fn downloads(count: usize) -> Html {
    let Some(req) = Req::current() else { return html! {} };
    let what = cut(count).map(|free| format!("las primeras {} ", fmt::int(free as u64)));
    let href = |format: &Format| {
        let here = req.with_param("formato", Some(format.as_str()));
        here.replacen(&req.path, &format!("{}/archivo", req.path), 1)
    };
    html! {
        div.row {
            @for format in Format::ALL {
                a.btn.small href=(href(format)) data-file {
                    "Descargar " (what.as_deref().unwrap_or_default()) "en " (format.label())
                }
            }
        }
    }
}

/// What goes under a list of `count` rows: its other pages, and the file with all of them. Without
/// a plan both have only the first ones, and it says so.
pub fn under(count: usize, page: usize, pages: usize) -> Html {
    html! {
        (ui::pager_for(page, pages))
        @if let Some(free) = cut(count) {
            p {
                "Sin un plan ves las primeras " (fmt::int(free as u64)) " de "
                (fmt::count(count as u64, "fila", "filas")) ". "
                a href="/planes" { "Ver los planes" }
            }
        }
        @if count > 1 { (downloads(count)) }
    }
}

/// Sends a list as a file called `traza-{name}`. The last column says where its rows came from,
/// so it is still there when somebody copies only a part. Without a plan the file has only the
/// first rows, and both its name and that column tell it.
pub fn send<'a>(
    caller: &Caller,
    format: Option<Format>,
    name: &str,
    mut sheet: Sheet,
    evidence: impl IntoIterator<Item = &'a Evidence>,
) -> Result<Response> {
    let (mut credit, mut name) = (credit(caller.get(), evidence), name.to_owned());
    let count = sheet.rows.len();
    if let Some(free) = cut(count) {
        sheet.rows.truncate(free);
        credit = format!("Primeras {free} filas de {count}. {credit}");
        name = format!("{name}-primeras-{free}");
    }
    let credit = Cell::Text(credit);
    sheet.names.push("Fuente".into());
    sheet.rows.iter_mut().for_each(|row| row.push(credit.clone()));
    sheet.send(caller, format.unwrap_or_default(), &name)
}

/// `SECOP II, contratos, leído el 25 dic 2026 en https://…, licencia CC BY-SA 4.0`
fn credit<'a>(lake: &Lake, evidence: impl IntoIterator<Item = &'a Evidence>) -> String {
    let mut told: Vec<String> = Vec::new();
    for one in evidence {
        let name = portal::name(&one.dataset);
        let mut line = if portal::sample(lake, &one.dataset) {
            format!("{name}, datos de ejemplo inventados")
        } else {
            let day = time::date(one.fetched_at.local_date());
            let page = portal::page(&one.dataset);
            format!("{name}, leído el {day} en {page}, licencia {LICENCE}")
        };
        if !one.complete {
            line.push_str(", lectura incompleta");
        }
        if !told.contains(&line) {
            told.push(line);
        }
    }
    told.join("; ")
}

/// Contracts one by one, with what happened to each one when somebody looked at that.
pub fn contracts<'a>(
    contracts: impl IntoIterator<Item = &'a Contract>,
    after: Option<&After>,
) -> Sheet {
    let names = [
        "Contrato",
        "Referencia",
        "Entidad",
        "NIT de la entidad",
        "Municipio de la entidad",
        "Departamento de la entidad",
        "Proveedor",
        "NIT del proveedor",
        "Objeto",
        "Categoría",
        "Tipo",
        "Modalidad",
        "Estado",
        "Firmado",
        "Empieza",
        "Termina",
        "Valor en pesos",
        "Días añadidos",
        "Pesos añadidos",
        "Veces suspendido",
        "Enlace",
    ];
    let row = |contract: &Contract| {
        let after = after.filter(|after| after.knows(contract));
        let supplier = &contract.supplier;
        vec![
            Cell::text(Some(&contract.id)),
            Cell::text(contract.row.string("referencia_del_contrato")),
            Cell::text(Some(&contract.buyer.name)),
            Cell::text(contract.buyer.nit.as_ref()),
            Cell::text(contract.city.as_deref().map(places::town)),
            Cell::text(contract.department.as_deref().map(places::usual)),
            Cell::text(Some(&supplier.name)),
            Cell::text(supplier.nit.as_ref()),
            Cell::text(Some(&contract.object)),
            Cell::text(category(contract.category.as_deref())),
            Cell::text(contract.kind.as_deref().map(sentence)),
            Cell::text(contract.way.as_deref().map(sentence)),
            Cell::text(contract.status.as_deref().map(capital)),
            Cell::day(contract.signed),
            Cell::day(contract.row.date("fecha_de_inicio_del_contrato")),
            Cell::day(contract.ends),
            Cell::number(contract.value),
            Cell::number(after.map(|after| after.days(contract))),
            Cell::number(after.map(|after| after.value(contract))),
            Cell::number(after.map(|after| after.stops(contract).len())),
            Cell::text(contract.url.as_ref()),
        ]
    };
    let mut sheet = Sheet::new("Contratos", names);
    sheet.rows.extend(contracts.into_iter().map(row));
    sheet
}

/// Entities that buy something. Those that pay with enough invoices also say how long they take,
/// when this installation can compare them.
pub fn buyers(found: &Buyers, board: Option<&Board>) -> Sheet {
    let names = [
        "Entidad",
        "Cuenta en SECOP II",
        "NIT",
        "Municipio",
        "Departamento",
        "Contratos",
        "Contratos con valor",
        "Valor en pesos",
        "Filas que la fuente repite",
        "Último contrato",
        "Siguiente compra estimada",
        "De dónde sale la estimación",
    ];
    let row = |buyer: &Buyer| {
        let account = buyer.key.bytes().all(|byte| byte.is_ascii_digit());
        let mut cells = vec![
            Cell::text(Some(&buyer.name)),
            Cell::text(account.then_some(&buyer.key)),
            Cell::text(buyer.nit.as_ref()),
            Cell::text(buyer.city.as_deref().map(places::town)),
            Cell::text(buyer.department.as_deref().map(places::usual)),
            Cell::number(Some(buyer.total.contracts)),
            Cell::number(Some(buyer.total.priced)),
            Cell::number(buyer.total.known()),
            Cell::number(Some(buyer.repeated)),
            Cell::day(buyer.last),
            Cell::text(buyer.rhythm.next.map(Month::code)),
            Cell::text(ground(&buyer.rhythm)),
        ];
        if let Some(board) = board {
            cells.extend(waits(board.pace(&buyer.key)));
        }
        cells
    };
    let mut sheet = Sheet::new("Compradores", names);
    if board.is_some() {
        sheet.names.extend(WAITS.map(str::to_owned));
    }
    sheet.rows.extend(found.buyers.iter().map(row));
    sheet
}

fn ground(rhythm: &Rhythm) -> Option<&'static str> {
    match rhythm.due {
        Due::Unknown => None,
        Due::Ahead if rhythm.firm => Some("Tres compras o más"),
        Due::Ahead => Some("Solo dos compras"),
        Due::Late => Some("Ya debía haber comprado"),
        Due::Stopped => Some("Quizá dejó de comprar"),
    }
}

/// What the payments of a body say, in the order of [`waits`].
const WAITS: [&str; 3] = [
    "Días en que paga la mitad",
    "Días en que paga tres de cada cuatro",
    "Facturas pagadas en 12 meses",
];

fn waits(pace: Option<&Pace>) -> [Cell; 3] {
    [
        Cell::number(pace.and_then(Pace::half)),
        Cell::number(pace.and_then(Pace::most)),
        Cell::number(pace.map(Pace::paid)),
    ]
}

/// Every body by how long it takes to pay.
pub fn payers<'a>(entries: impl IntoIterator<Item = &'a Entry>) -> Sheet {
    let mut names = vec!["Entidad", "Cuenta en SECOP II", "Lugar"];
    names.extend(WAITS);
    names.extend(["Facturas sin fecha de pago", "La más antigua sin fecha"]);
    let row = |entry: &Entry| {
        let mut cells = vec![
            Cell::text(Some(&entry.name)),
            Cell::text(Some(&entry.key)),
            Cell::text(entry.place.as_ref()),
        ];
        cells.extend(waits(Some(&entry.pace)));
        cells.extend([Cell::number(Some(entry.pace.unpaid)), Cell::day(entry.pace.oldest)]);
        cells
    };
    let mut sheet = Sheet::new("Entidades", names);
    sheet.rows.extend(entries.into_iter().map(row));
    sheet
}

pub fn processes(found: &Announced) -> Sheet {
    let names = [
        "Proceso",
        "Qué piden",
        "Entidad",
        "NIT",
        "Municipio",
        "Departamento",
        "Categoría",
        "Modalidad",
        "Publicado",
        "Cierra",
        "Precio base en pesos",
        "Enlace",
    ];
    let row = |item: &Announcement| {
        let record = &item.record;
        let published = record.reference_date.as_deref().and_then(|day| day.get(..10));
        vec![
            Cell::text(Some(&record.record_id)),
            Cell::text(Some(&record.description)),
            Cell::text(Some(&record.buyer_name)),
            Cell::text(record.buyer_identifier.as_ref()),
            Cell::text(record.buyer_city.as_deref().map(places::town)),
            Cell::text(record.buyer_department.as_deref().map(places::usual)),
            Cell::text(category(record.classification.as_deref())),
            Cell::text(item.way.as_deref().map(sentence)),
            Cell::day(published.and_then(|day| day.parse().ok())),
            Cell::day(item.closes),
            Cell::number(item.price),
            Cell::text(record.source_url.as_ref()),
        ]
    };
    let mut sheet = Sheet::new("Procesos", names);
    sheet.rows.extend(found.items.iter().map(row));
    sheet
}

/// Purchases planned for the coming months. Plans do not say where the entity is.
pub fn plans(found: &Announced) -> Sheet {
    let names = [
        "Plan",
        "Qué planean comprar",
        "Entidad",
        "NIT",
        "Categoría",
        "Modalidad",
        "Empieza",
        "Valor previsto en pesos",
        "Enlace",
    ];
    let row = |item: &Announcement| {
        let record = &item.record;
        vec![
            Cell::text(Some(&record.record_id)),
            Cell::text(Some(&record.description)),
            Cell::text(Some(&record.buyer_name)),
            Cell::text(record.buyer_identifier.as_ref()),
            Cell::text(category(record.classification.as_deref())),
            Cell::text(item.way.as_deref().map(sentence)),
            Cell::text(item.month.map(Month::code)),
            Cell::number(item.price),
            Cell::text(record.source_url.as_ref()),
        ]
    };
    let mut sheet = Sheet::new("Planes de compra", names);
    sheet.rows.extend(found.items.iter().map(row));
    sheet
}

/// Names of the categories that a text has, or the code of the ones that nobody named.
fn category(text: Option<&str>) -> Option<String> {
    let name =
        |code: &str| Class::parse(code).map_or_else(|| code.to_owned(), |class| class.name());
    Some(text?.split(';').map(|code| name(code.trim())).collect::<Vec<_>>().join("; "))
}

/// Companies that already sold something to the State.
pub fn sellers(found: &[Seller]) -> Sheet {
    let names = [
        "Proveedor",
        "NIT",
        "Unión de varias empresas",
        "Contratos",
        "Contratos con valor",
        "Valor en pesos",
        "Último contrato",
    ];
    let row = |seller: &Seller| {
        vec![
            Cell::text(Some(&seller.name)),
            Cell::text(seller.nit.as_ref()),
            Cell::text(Some(if seller.group { "Sí" } else { "No" })),
            Cell::number(Some(seller.total.contracts)),
            Cell::number(Some(seller.total.priced)),
            Cell::number(seller.total.known()),
            Cell::day(seller.last),
        ]
    };
    let mut sheet = Sheet::new("Proveedores", names);
    sheet.rows.extend(found.iter().map(row));
    sheet
}

/// Companies as the directories describe them, each one with the name that a page gives it.
pub fn companies<'a>(found: impl IntoIterator<Item = (&'a str, &'a Company)>) -> Sheet {
    let names = [
        "Empresa",
        "NIT",
        "Municipio",
        "Departamento",
        "Cámara de comercio",
        "Actividad principal",
        "Código de la actividad",
        "Estado del registro",
        "Registrada desde",
        "Última renovación",
        "Directorio",
    ];
    let row = |(name, company): (&str, &Company)| {
        let profile = &company.profile;
        vec![
            Cell::text(Some(name)),
            Cell::text(Some(&company.nit)),
            Cell::text(profile.city.as_deref().map(places::town)),
            Cell::text(profile.department.as_deref().map(places::usual)),
            Cell::text(profile.chamber.as_deref().map(places::town)),
            Cell::text(profile.activity.as_deref().and_then(ciiu::name)),
            Cell::text(profile.activity.as_ref()),
            Cell::text(profile.status.as_deref().map(|status| capital(&status.to_lowercase()))),
            Cell::day(profile.registered_on),
            Cell::number(profile.renewed),
            Cell::text(Some(company.directory.label())),
        ]
    };
    let mut sheet = Sheet::new("Empresas", names);
    sheet.rows.extend(found.into_iter().map(row));
    sheet
}
