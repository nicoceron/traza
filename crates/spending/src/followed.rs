//! What there is to know today about the public money of a place that somebody follows: each
//! report of its government and the projects that it begins to pay.

use std::collections::HashMap;

use futures::future::try_join_all;
use traza_kit::{Result, fmt};
use traza_market::{
    followed::{Item, List, Look, Subject, gone, unknown},
    portal,
};
use traza_territory::places::{self, Level, Place};
use traza_web::App;

use crate::{
    body,
    detail::{Detail, Share},
    history::{History, Report},
    money::Budget,
    projects, ui,
    words::written_in,
};

/// Numbers of projects that fit in one question.
const TOGETHER: usize = 100;
/// Projects of one look whose names are asked for.
const NAMED: usize = 300;

/// The government that spends the money of the place with a code.
pub fn subject(code: &str) -> Result<Subject> {
    let place = places::get(code).map(body::reporting);
    let place = place.filter(|place| body::code(place).is_some()).ok_or_else(unknown)?;
    let title = Some(name(place));
    Ok(Subject { key: place.code.to_owned(), href: body::href(place), title })
}

/// `Gasto de Medellín`, `Gasto de Antioquia, departamento`
fn name(place: &Place) -> String {
    match place.level {
        Level::Department => format!("Gasto del departamento de {}", place.short()),
        _ => format!("Gasto de {}", place.full()),
    }
}

/// Looks at the money of a place. Names are only asked for the projects that are not `known`.
pub async fn place(app: &App, key: &str, known: impl Fn(&str) -> bool) -> Result<Look> {
    let place = places::get(key).ok_or_else(gone)?;
    let code = body::code(place).ok_or_else(gone)?;
    let history = History::read(app, &code).await?;
    let mut lists = vec![List {
        name: "informes",
        dataset: portal::SPENDING,
        items: history.reports.iter().rev().map(|report| published(place, report)).collect(),
        cut: false,
    }];
    if let Some(last) = history.reports.last() {
        let detail = Detail::read(app, &code, last).await?;
        let shares = detail.projects(None);
        let numbers = shares.iter().map(|share| share.key.clone());
        let new: Vec<String> = numbers.filter(|number| !known(number)).take(NAMED).collect();
        let asked = new.chunks(TOGETHER).map(|numbers| projects::named(app, numbers));
        let names: HashMap<String, String> = try_join_all(asked)
            .await?
            .into_iter()
            .flat_map(|(found, _)| found)
            .map(|(number, project)| (number, written_in(&project.name, Some(&place.name))))
            .collect();
        lists.push(List {
            name: "proyectos",
            dataset: portal::SPENDING,
            items: shares.iter().map(|share| begun(place, last, share, &names)).collect(),
            cut: !detail.evidence.complete,
        });
    }
    Ok(Look { title: Some(name(place)), detail: None, lists })
}

fn published(place: &Place, report: &Report) -> Item {
    let total = report.total(Budget::This);
    let period = report.cut.title();
    Item {
        key: format!("{}-{:02}", report.cut.year, report.cut.month),
        news: format!("Publicó su gasto de {period}"),
        title: format!("Gasto de {period}"),
        detail: ui::lead(report),
        href: Some(format!(
            "{}?anio={}&corte={}",
            body::href(place),
            report.cut.year,
            report.cut.month
        )),
        on: None,
        facts: vec![
            ("lo comprometido", fmt::cop(total.committed)),
            ("lo pagado", fmt::cop(total.paid)),
        ],
    }
}

fn begun(place: &Place, report: &Report, share: &Share, names: &HashMap<String, String>) -> Item {
    let number = &share.key;
    let name = names.get(number).cloned();
    Item {
        key: number.clone(),
        news: "Empezó a gastar en un proyecto".into(),
        title: name.unwrap_or_else(|| format!("Proyecto {number}")),
        detail: format!(
            "Lleva {} comprometidos de {}.",
            fmt::cop_short(share.amounts.committed),
            report.cut.title()
        ),
        href: Some(format!("{}/{number}", body::href(place))),
        on: None,
        facts: Vec::new(),
    }
}
