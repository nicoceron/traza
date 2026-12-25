//! What the team of the demonstration follows, as if it had begun some days ago.

use traza_db::Actor;
use traza_kit::{Result, fmt};
use traza_market::followed::Look;
use traza_web::Shared;

use super::{
    Kind,
    compare::{Seen, compare},
    follow, look, thing,
};

/// Made-up things, one of each kind, and how their pages call them.
const THINGS: [(Kind, &str, &str); 5] = [
    (Kind::Place, "05001", ""),
    (Kind::Company, "999000103", "Suministros Andinos de Muestra SAS"),
    (Kind::Search, "q=papelería&etapa=procesos", ""),
    (Kind::Contract, "CO1.PCCNTR.99010009", ""),
    (Kind::Body, "709000201", ""),
];
/// Kinds that a second person also follows.
const SHARED: [Kind; 2] = [Kind::Body, Kind::Contract];
/// Pesos that the contract was worth before the last change that its table tells.
const WORTH: i64 = 40_700_000;

/// Follows some things in the name of the first person, and some of them in that of the second
/// one. It only happens once, so whoever stops following them is not contradicted.
pub async fn example(app: &Shared, tenant: &str, [first, second]: [&str; 2]) -> Result<()> {
    let system = Actor::system("setup").within(tenant);
    let known = "SELECT 1 FROM follow_reader WHERE tenant_id = ?";
    if app.db.read(&system, |tx| tx.exists(known, [tenant]))? {
        return Ok(());
    }
    for (kind, key, title) in THINGS {
        let subject = kind.subject(key)?;
        let nothing = Seen::default();
        let now = traza_kit::At::now();
        let today = look::read(app, kind, &subject.key, now, Some(&nothing)).await?;
        app.db.write(&system, |tx| {
            let own = tx.as_person(first, tenant)?;
            let (id, _) = follow(&own, true, kind, &subject, title)?;
            if SHARED.contains(&kind) {
                follow(&tx.as_person(second, tenant)?, true, kind, &subject, title)?;
            }
            let (seen, _) = compare(None, before(today.clone()), tx.now().local_date());
            look::done(tx, &thing(&own, true, &id)?, Some(seen), today)
        })?;
    }
    Ok(())
}

/// The same look before the last thing of each table arrived.
fn before(mut look: Look) -> Look {
    for list in &mut look.lists {
        if let Some(last) = list.items.iter().position(|item| !item.key.is_empty()) {
            list.items.remove(last);
        }
        let facts = list.items.iter_mut().flat_map(|item| &mut item.facts);
        for (_, value) in facts.filter(|(name, _)| *name == "el valor") {
            *value = fmt::cop(WORTH.into());
        }
    }
    look
}
