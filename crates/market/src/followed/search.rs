//! A search: what public bodies open, plan or sign with the words of somebody who sells.

use traza_kit::{Result, Str, fmt, text::fold};
use traza_web::App;

use super::{Item, List, Look, Subject, calls, deals, process, short, signed, unknown};
use crate::{
    buyers::{announced, search::Search},
    portal::PLANS,
    ui::address::{Address, Stage, place, topic},
};

/// A search that somebody writes, ready to be asked again another day.
struct Question {
    subject: Subject,
    stage: Stage,
    search: Search,
}

/// The search with an address of the pages of buyers.
pub fn question(text: &str) -> Result<Subject> {
    Ok(Question::read(text)?.subject)
}

impl Question {
    /// It counts from now on, so the years of the address say nothing.
    fn read(text: &str) -> Result<Self> {
        let address: Address = serde_html_form::from_str(text).map_err(|_| unknown())?;
        let search = address.search()?;
        search.check()?;
        let stage = address.stage();
        // Plans do not say in which department the body is.
        let dep = address.dep.clone().filter(|_| stage != Stage::Plans);
        let part = (stage != Stage::Buyers).then_some(("etapa", stage.as_str()));
        let link = |path: &str, words: &str| {
            let own = Address {
                q: Str::clip(words),
                familia: address.familia.clone(),
                dep: dep.clone(),
                ..Address::default()
            };
            own.link(path, part.as_slice())
        };
        let what = match stage {
            Stage::Processes => "Procesos abiertos",
            Stage::Plans => "Planes de compra",
            Stage::Buyers => "Contratos",
        };
        let place = if dep.is_some() { place(&search) } else { String::new() };
        let words = address.q.split_whitespace().collect::<Vec<_>>().join(" ");
        let subject = Subject {
            // The same for whoever writes the words with other capitals or accents.
            key: link("", &fold(&words)).trim_start_matches('?').to_owned(),
            href: link("/customers", &words),
            title: Some(format!("{what} de {}{place}", topic(&search))),
        };
        Ok(Self { subject, stage, search })
    }
}

/// Looks at what a search finds in its part.
pub async fn search(app: &App, key: &str) -> Result<Look> {
    let Question { stage, search, .. } = Question::read(key)?;
    let list = match stage {
        Stage::Processes => {
            let found = announced::processes(app, &search).await?;
            calls(&found.items, !found.evidence.complete, |one| {
                format!("{} abrió {}", one.record.buyer_name, process(one))
            })
        }
        Stage::Plans => plans(app, &search).await?,
        Stage::Buyers => deals(&signed(app, search.topic()).await?, |contract| {
            format!("{} firmó con {}", contract.buyer.name, contract.supplier.name)
        }),
    };
    Ok(Look { title: None, detail: None, lists: vec![list] })
}

async fn plans(app: &App, search: &Search) -> Result<List> {
    let found = announced::every_plan(app, search).await?;
    let item = |one: &announced::Announcement| {
        let month = one.month.map(crate::buyers::rhythm::Month::long);
        let mut facts = Vec::new();
        facts.extend(month.clone().map(|month| ("el mes en que empieza", month)));
        facts.extend(one.price.map(|price| ("el valor previsto", fmt::cop(price))));
        let price = one.price.map(|price| format!(" de {}", fmt::cop_short(price)));
        Item {
            key: one.record.record_id.clone(),
            news: format!(
                "{} planea una compra{}",
                one.record.buyer_name,
                price.unwrap_or_default()
            ),
            title: short(&one.record.description),
            detail: month.map_or_else(
                || "No dice en qué mes empieza.".into(),
                |month| format!("Espera empezar en {month}."),
            ),
            href: one.record.source_url.clone(),
            on: None,
            facts,
        }
    };
    Ok(List {
        name: "planes",
        dataset: PLANS,
        items: found.items.iter().map(item).collect(),
        cut: !found.evidence.complete,
    })
}
