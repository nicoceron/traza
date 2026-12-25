//! Who owns a company according to a declaration, one table per company of the chain.

use traza_web::{
    Html, html,
    ui::{self, Column, Line, cell, num},
};

use crate::{
    ownership::{Directness, Gap, Measure, Party, Summary, Table},
    slug::Slug,
};

/// Said to the team wherever owners are shown.
pub(super) const DECLARED: &str =
    "Es lo que alguien declaró. Traza no consulta ningún registro de dueños.";

/// `33.5` as `33,5 %`.
pub(super) fn share(text: &str) -> String {
    format!("{} %", text.replace('.', ","))
}

/// Declared and missing parts of what is held directly of one company.
pub(super) fn direct<'a>(
    summary: &'a Summary,
    target: Option<&Slug>,
    measure: Measure,
) -> Option<(&'a str, &'a str)> {
    let mut totals = summary.totals.iter();
    let total = totals.find(|total| {
        total.target.as_ref() == target
            && total.directness == Directness::Direct
            && total.measure == measure
    })?;
    Some((&total.declared, &total.undeclared))
}

/// One table per company, the one asked about first, with what each leaves open.
pub(super) fn chart(table: &Table, subject: &str) -> Html {
    let Ok(summary) = table.summary() else { return html! {} };
    let mut owned: Vec<Option<&Slug>> = vec![None];
    for held in &table.holdings {
        let target = held.target.as_ref();
        if !owned.contains(&target) {
            owned.push(target);
        }
    }
    let name = |id: &Slug| table.party(id).map_or("", |party| party.name.as_str());
    let votes = table.holdings.iter().any(|held| held.measure == Measure::Voting);
    html! {
        div.stack {
            @for target in &owned {
                (company(table, &summary, *target, target.map_or(subject, name), votes))
            }
            @if !votes && !table.holdings.is_empty() {
                p.muted { "No se declaró cómo se reparten los votos." }
            }
            @if owned.len() > 1 && !summary.effective.is_empty() { (finals(table, &summary, subject)) }
            @if !summary.chain_gaps.is_empty() {
                section {
                    h3 { "Lo que falta de la cadena" }
                    ul { @for gap in &summary.chain_gaps {
                        li {
                            @match gap.reason {
                                Gap::Incomplete => { "No se sabe si están todos los dueños de " (name(&gap.party_id)) "." }
                                Gap::WithoutHolders => { "No aparece ningún dueño de " (name(&gap.party_id)) "." }
                            }
                        }
                    } }
                }
            }
        }
    }
}

fn company(
    table: &Table,
    summary: &Summary,
    target: Option<&Slug>,
    name: &str,
    votes: bool,
) -> Html {
    let held = |measure: Measure, holder: &Party, directness: Directness| {
        let mut holdings = table.holdings.iter();
        let found = holdings.find(|held| {
            held.target.as_ref() == target
                && held.holder == holder.party_id
                && held.measure == measure
                && held.directness == directness
        });
        found.map(|held| {
            (share(&held.percentage.value().normalize().to_string()), held.note.as_str())
        })
    };
    let mut rows = Vec::new();
    for party in &table.parties {
        for directness in [Directness::Direct, Directness::Indirect] {
            let (economic, voting) = (
                held(Measure::Economic, party, directness),
                held(Measure::Voting, party, directness),
            );
            let Some((_, note)) = economic.as_ref().or(voting.as_ref()) else { continue };
            let mut row = vec![
                cell(html! {
                    strong { (party.name) }
                    small { (identity(party)) @if directness == Directness::Indirect { ", a través de otros" } }
                    @if !note.is_empty() { small { (note) } }
                }),
                num(economic.map(|(share, _)| share)),
            ];
            if votes {
                row.push(num(voting.map(|(share, _)| share)));
            }
            rows.push(row);
        }
    }
    let sums = [Measure::Economic, Measure::Voting].map(|measure| direct(summary, target, measure));
    let [economic, voting] = sums;
    let missing: Vec<_> = [(economic, "de la participación"), (voting, "de los votos")]
        .into_iter()
        .filter_map(|(sum, of)| Some((sum?.1, of)))
        .filter(|(missing, _)| *missing != "0")
        .map(|(missing, of)| format!("el {} {of}", share(missing)))
        .collect();
    let missing = missing.join(" y ");
    let total = |sum: Option<(&str, &str)>| match sum {
        Some((declared, _)) => cell(share(declared)),
        None => cell(""),
    };
    let mut columns = vec![Column::new("Dueño"), Column::num("Participación")];
    let mut sum = vec![cell("Suma de los dueños directos"), total(economic)];
    if votes {
        columns.push(Column::num("Votos"));
        sum.push(total(voting));
    }
    html! {
        section {
            // The page already says whose owners the first table lists.
            @if target.is_some() { h3 { "Dueños de " (name) } }
            @if rows.is_empty() {
                p.muted { "No hay ninguna participación registrada." }
            } @else {
                (ui::table(columns).label(format!("Dueños de {name}")).rows(rows).footer(sum))
            }
            @if !missing.is_empty() {
                p { (ui::line_with(Line::Missing, &format!("Falta saber de quién es {missing}."))) }
            }
        }
    }
}

fn identity(party: &Party) -> String {
    match (party.identifier_scheme, &party.identifier_value) {
        (Some(scheme), Some(value)) => format!("{} {value}", scheme.label()),
        _ => format!("{}, sin documento", party.kind.label()),
    }
}

/// What each person ends up holding through the whole chain.
fn finals(table: &Table, summary: &Summary, subject: &str) -> Html {
    let rows = |measure: Measure| -> Vec<_> {
        let mut found: Vec<_> = summary
            .effective
            .iter()
            .filter(|item| item.measure == measure)
            .map(|item| {
                let name = table.party(&item.party_id).map_or("", |party| party.name.as_str());
                let part: f64 = item.percentage.parse().unwrap_or_default();
                (name.to_owned(), None, part, share(&item.percentage))
            })
            .collect();
        found.sort_by(|a, b| b.2.total_cmp(&a.2));
        found
    };
    let (economic, voting) = (rows(Measure::Economic), rows(Measure::Voting));
    html! {
        section {
            h3 { "Personas al final de la cadena de " (subject) }
            @if !economic.is_empty() { p.muted { "Participación" } (ui::figure_list(&economic)) }
            @if !voting.is_empty() { p.muted { "Votos" } (ui::figure_list(&voting)) }
            p.muted { "Se calcula multiplicando las participaciones directas que se declararon. Lo que falta no se cuenta." }
        }
    }
}
