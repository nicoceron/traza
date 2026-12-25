//! A company: what it signs with the State and the fines that a public body gives it.

use chrono::NaiveDate;
use traza_kit::{Result, fmt, nit, time};
use traza_net::lake::one_of;
use traza_web::App;

use super::{Item, List, Look, Subject, deals, signed, unknown};
use crate::{
    companies::procurement::{Account, Link, accounts},
    life::{self, Fine},
    lists::SECOP2,
    ui::contract::href,
};

/// The company with a tax number.
pub fn firm(text: &str) -> Result<Subject> {
    let key = nit::company(text).ok_or_else(unknown)?;
    Ok(Subject { href: format!("/suppliers/{key}"), key, title: None })
}

/// Looks at the company with a tax number.
pub async fn company(app: &App, nit: &str) -> Result<Look> {
    // Only what is surely its own: an account that somebody else also holds says nothing.
    let own: Vec<Account> =
        accounts(app, nit).await?.into_iter().filter(|account| account.doubt.is_none()).collect();
    let codes: Vec<&str> = own.iter().map(|account| account.code.as_str()).collect();
    if codes.is_empty() {
        return Ok(Look::default());
    }
    let numbers: Vec<i64> = codes.iter().filter_map(|code| code.parse().ok()).collect();
    let (mut contracts, fines) = tokio::try_join!(
        signed(app, one_of("codigo_proveedor", codes)),
        life::fines_of(app, &numbers),
    )?;
    let since = |code: Option<&str>, day: Option<NaiveDate>| {
        let account = own.iter().find(|account| Some(account.code.as_str()) == code);
        account.zip(day).is_some_and(|(account, day)| account.link(day) == Link::Own)
    };
    contracts.0.retain(|contract| since(contract.supplier.code.as_deref(), contract.signed));
    Ok(Look {
        title: None,
        detail: None,
        lists: vec![
            deals(&contracts, |contract| format!("Firmó un contrato con {}", contract.buyer.name)),
            List {
                name: "multas",
                dataset: SECOP2,
                items: fines.iter().map(|(contract, one)| fine(contract.as_deref(), one)).collect(),
                cut: false,
            },
        ],
    })
}

fn fine(contract: Option<&str>, fine: &Fine) -> Item {
    let act = fine.act.clone().unwrap_or_else(|| "Acto sin número".into());
    let day = fine.on.map(|day| format!(" Es del {}.", time::date(day))).unwrap_or_default();
    let why = fine.why.as_ref().map(|why| format!(" {why}.")).unwrap_or_default();
    let mut facts = Vec::new();
    facts.extend(fine.state.clone().map(|state| ("el estado de la multa", state)));
    facts.extend(fine.value.map(|value| ("el valor de la multa", fmt::cop(value))));
    Item {
        key: format!("{}:{act}", contract.unwrap_or_default()),
        news: match fine.value {
            Some(value) => format!("Aparece con una sanción de {}", fmt::cop(value)),
            None => "Aparece con una sanción".into(),
        },
        title: format!("{}, {act}", fine.kind),
        detail: format!("{day}{why}").trim().to_owned(),
        href: contract.map(href),
        on: fine.on,
        facts,
    }
}
