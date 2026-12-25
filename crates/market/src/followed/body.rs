//! A public body: what it signs with companies and the processes it opens.

use traza_kit::Result;
use traza_web::App;

use super::{Look, Subject, calls, deals, process, signed, unknown};
use crate::{
    buyers::{announced, search::rows_of},
    ui::step,
};

/// The body with a key of the pages of buyers: its account, its tax number or its name.
pub fn buyer(key: &str) -> Result<Subject> {
    let digits = |text: &str| !text.is_empty() && text.bytes().all(|b| b.is_ascii_digit());
    let known = match (key.strip_prefix("nit-"), key.strip_prefix("nombre-")) {
        (Some(nit), _) => digits(nit) && nit.len() <= 12,
        (_, Some(name)) => !name.trim().is_empty() && !name.contains(char::is_control),
        _ => digits(key) && key.len() <= 12,
    };
    if !known {
        return Err(unknown());
    }
    let href = format!("/customers/{}", step(key));
    Ok(Subject { key: key.to_owned(), href, title: None })
}

/// Looks at the body with an account of SECOP II.
pub async fn body(app: &App, key: &str) -> Result<Look> {
    let keys = [key.to_owned()];
    let (contracts, open) = tokio::try_join!(
        signed(app, rows_of(&keys, false, "nombre_entidad")),
        announced::processes_of(app, key),
    )?;
    let name = contracts.0.first().map(|contract| contract.buyer.name.clone());
    let name = name.or_else(|| Some(open.items.first()?.record.buyer_name.clone()));
    Ok(Look {
        title: name,
        detail: None,
        lists: vec![
            calls(&open.items, !open.evidence.complete, |one| format!("Abrió {}", process(one))),
            deals(&contracts, |contract| {
                format!("Firmó un contrato con {}", contract.supplier.name)
            }),
        ],
    })
}
