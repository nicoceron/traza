//! A contract: more time or money, stops, guarantees, invoices, deliveries, fines and its end.

use chrono::TimeDelta;
use traza_kit::{Result, fmt, text::excerpt, time};
use traza_web::App;

use super::{Item, List, Look, Subject, gone, unknown};
use crate::{
    life::{self, Delivery, Event, Guarantee, Kind, One, Parts},
    names::sentence,
    payments::{Invoice, of_contract},
    portal::{CHANGES, CONTRACTS, GUARANTEES, PAUSES, PAYMENTS, PROGRESS},
    ui::{
        contract::{href, is_number},
        inside,
    },
};

/// Days before an end in which it becomes news.
const NEAR: TimeDelta = TimeDelta::days(30);

/// The contract with a number of SECOP II.
pub fn deal(text: &str) -> Result<Subject> {
    if !is_number(text) {
        return Err(unknown());
    }
    let key = text.trim().to_uppercase();
    Ok(Subject { href: href(&key), title: Some(format!("Contrato {key}")), key })
}

/// Looks at the contract with a number of SECOP II.
pub async fn contract(app: &App, id: &str) -> Result<Look> {
    let one = life::one(app, id).await?.ok_or_else(gone)?;
    if one.contract.supplier.person {
        return Err(gone());
    }
    let ids = [id.to_owned()];
    let (changes, pauses, guarantees, deliveries, fines, invoices) = tokio::try_join!(
        life::changes(app, &ids),
        life::pauses(app, &ids),
        life::guarantees(app, &ids),
        life::progress(app, &ids),
        life::fines(app, &ids),
        of_contract(app, id),
    )?;
    let parts = Parts {
        changes: changes.get(id),
        pauses: pauses.get(id),
        guarantees: guarantees.get(id),
        deliveries: &[],
        fines: fines.get(id),
    };
    let page = href(id);
    let own = |kinds: &[Kind], dataset, name| {
        let events = life::story(&one, &parts).into_iter();
        let items = events.filter(|event| kinds.contains(&event.kind)).map(|event| told(&event));
        list(name, dataset, items.rev())
    };
    let mut lists = vec![
        list("contrato", CONTRACTS, std::iter::once(itself(&one)).chain(end(&one))),
        list("pagos", PAYMENTS, invoices.items.iter().flat_map(paid)),
        own(&[Kind::Changed, Kind::Asked], CHANGES, "cambios"),
        own(&[Kind::Stopped, Kind::Resumed], PAUSES, "suspensiones"),
        own(&[Kind::Fined], crate::lists::SECOP2, "sanciones"),
        list("entregas", PROGRESS, deliveries.get(id).iter().filter_map(came)),
    ];
    let mut insured = own(&[Kind::Insured], GUARANTEES, "garantias");
    insured.items.extend(guarantees.get(id).iter().filter_map(ending));
    lists.push(insured);
    for item in lists.iter_mut().flat_map(|list| &mut list.items) {
        item.href = Some(page.clone());
    }
    let reference = one.facts.reference.as_deref().unwrap_or(id);
    let object = one.facts.object.as_deref().unwrap_or(&one.contract.object);
    let parties = format!("{} con {}", one.contract.buyer.name, one.contract.supplier.name);
    Ok(Look {
        title: Some(format!("Contrato {reference}")),
        detail: Some(format!("{}. {parties}.", excerpt(&sentence(object), 120))),
        lists,
    })
}

fn list(name: &'static str, dataset: &'static str, items: impl Iterator<Item = Item>) -> List {
    List { name, dataset, items: items.collect(), cut: false }
}

/// What the row of the contract says of itself.
fn itself(one: &One) -> Item {
    let contract = &one.contract;
    let mut facts = Vec::new();
    facts.extend(contract.status.clone().map(|status| ("el estado", status)));
    facts.extend(contract.value.map(|value| ("el valor", fmt::cop(value))));
    facts.extend(contract.ends.map(|day| ("la fecha de fin", time::date(day))));
    facts.extend(contract.paid.map(|value| ("lo pagado", fmt::cop(value))));
    Item { facts, ..Item::default() }
}

/// The end of the contract, when it is near and when it comes.
fn end(one: &One) -> Option<Item> {
    let (today, ends) = (time::today(), one.contract.ends?);
    let day = time::date(ends);
    let (key, news) = match ends - today {
        left if left > NEAR => return None,
        left if left > TimeDelta::zero() => ("cerca", format!("Termina el {day}")),
        _ => ("fin", format!("Llegó su fecha de fin, el {day}")),
    };
    Some(Item {
        key: format!("{key}:{ends}"),
        news,
        on: (key == "fin").then_some(ends),
        ..Item::default()
    })
}

fn told(event: &Event) -> Item {
    let what = match event.kind {
        Kind::Changed => "Se aprobó un cambio",
        Kind::Asked => "Pidieron un cambio",
        Kind::Fined => "Aparece con una sanción",
        Kind::Insured => "Tiene una garantía nueva",
        _ => "",
    };
    // A stop and a return already say what happened.
    let (news, title) = if what.is_empty() {
        (event.title.clone(), String::new())
    } else {
        (what.to_owned(), event.title.clone())
    };
    let why = event.detail.as_ref().map(|why| format!(" {}", why.trim())).unwrap_or_default();
    let key = match event.kind {
        // Its title says everything it covers, and those rows do not arrive together.
        Kind::Insured => format!("{}:{}", event.kind, event.on),
        _ => format!("{}:{}:{}", event.kind, event.on, event.title),
    };
    Item {
        key,
        news,
        title,
        detail: format!("Es del {}.{why}", time::date(event.on)),
        on: Some(event.on),
        ..Item::default()
    }
}

/// A guarantee that is about to end.
fn ending(one: &Guarantee) -> Option<Item> {
    let (today, until) = (time::today(), one.until?);
    (until > today && until - today <= NEAR).then(|| Item {
        key: format!("vence:{}:{until}", one.covers),
        news: format!("Una garantía vence el {}", time::date(until)),
        title: one.covers.clone(),
        detail: one.insurer.as_ref().map(|name| format!("La dio {name}.")).unwrap_or_default(),
        ..Item::default()
    })
}

/// An invoice when it arrives and when it is paid.
fn paid(invoice: &Invoice) -> Vec<Item> {
    let name = match &invoice.number {
        Some(number) => format!("la factura {number}"),
        None => "una factura sin número".into(),
    };
    let key = format!(
        "{}:{}",
        invoice.number.as_deref().unwrap_or_default(),
        invoice.received.or(invoice.paid).map(|day| day.to_string()).unwrap_or_default(),
    );
    let value = invoice.value.map(|value| format!(" Es de {}.", fmt::cop(value)));
    let value = value.unwrap_or_default();
    let item = |what: &str, news: String, on, detail: String| Item {
        key: format!("{what}:{key}"),
        news,
        detail: format!("{detail}{value}"),
        on,
        ..Item::default()
    };
    if invoice.void() {
        let state = invoice.state.as_deref().map(inside).unwrap_or_default();
        let detail = format!("Quedó como «{state}».");
        return vec![item("nula", format!("No se va a pagar {name}"), None, detail)];
    }
    let mut out = Vec::new();
    if let Some(day) = invoice.received {
        let detail = format!("Llegó el {}.", time::date(day));
        out.push(item("recibida", format!("Recibieron {name}"), Some(day), detail));
    }
    if let Some(day) = invoice.paid {
        let wait = invoice.days().map(|days| match days {
            0 => ", el mismo día en que llegó".to_owned(),
            days => format!(", {} después de recibirla", fmt::count(days, "día", "días")),
        });
        let detail = format!("El {}{}.", time::date(day), wait.unwrap_or_default());
        out.push(item("pagada", format!("Pagaron {name}"), Some(day), detail));
    }
    out
}

fn came(delivery: &Delivery) -> Option<Item> {
    let day = delivery.came?;
    let late = delivery.due.map(|due| (day - due).num_days()).filter(|days| *days > 0);
    let late =
        late.map(|days| format!(", {} después de lo planeado", fmt::count(days, "día", "días")));
    Some(Item {
        key: format!("{}:{}", delivery.name, delivery.due.unwrap_or(day)),
        news: "Registraron una entrega".into(),
        title: delivery.name.clone(),
        detail: format!("Llegó el {}{}.", time::date(day), late.unwrap_or_default()),
        on: Some(day),
        ..Item::default()
    })
}
