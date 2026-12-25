//! The rows that say who owns a company, the same for the team and for the outside company.
//!
//! Each row says that someone holds part of a company. Names tie the rows together: a person may
//! be in several, and a company that owns another one has rows of its own.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_kit::{Error, List, Result, Str, text::fold, unchecked};
use traza_web::{
    Html, html, options,
    ui::{self},
};

use crate::{
    declaration::Voice,
    ownership::{Directness, Holding, Measure, Party, PartyKind, Percentage, Scheme, Table},
    slug::Slug,
};

/// Everything a form about owners sends. The outside company only fills in the date and the
/// rows; the team also says whose word it is.
#[derive(Debug, Clone, Default, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Listed {
    pub version: Option<i64>,
    pub as_of: Option<NaiveDate>,
    pub subject: Option<Str<1, 300>>,
    pub provenance: Option<Voice>,
    pub source: Option<String>,
    #[serde(default)]
    pub citation: Str<0, 500>,
    #[serde(default)]
    pub notes: Str<0, 2000>,
    #[serde(default, rename = "name[]")]
    name: Vec<String>,
    #[serde(default, rename = "economic[]")]
    economic: Vec<String>,
    #[serde(default, rename = "kind[]")]
    kind: Vec<String>,
    #[serde(default, rename = "scheme[]")]
    scheme: Vec<String>,
    #[serde(default, rename = "identifier[]")]
    identifier: Vec<String>,
    #[serde(default, rename = "voting[]")]
    voting: Vec<String>,
    #[serde(default, rename = "target[]")]
    target: Vec<String>,
    #[serde(default, rename = "directness[]")]
    directness: Vec<String>,
    #[serde(default, rename = "complete[]")]
    complete: Vec<String>,
    #[serde(default, rename = "note[]")]
    note: Vec<String>,
}
unchecked!(Listed);

/// One row as it was written.
struct Row<'a> {
    name: &'a str,
    economic: &'a str,
    kind: PartyKind,
    scheme: Option<Scheme>,
    identifier: &'a str,
    voting: &'a str,
    target: &'a str,
    directness: Directness,
    complete: bool,
    note: &'a str,
}

fn unclear(code: &'static str, message: impl Into<String>) -> Error {
    Error::invalid(code, message.into())
}

impl Listed {
    fn rows(&self) -> Result<Vec<Row<'_>>> {
        let columns = [
            &self.economic,
            &self.kind,
            &self.scheme,
            &self.identifier,
            &self.voting,
            &self.target,
            &self.directness,
            &self.complete,
            &self.note,
        ];
        if columns.iter().any(|column| column.len() != self.name.len()) {
            return Err(Error::validation(None, "PARAMETERS_INVALID"));
        }
        let rows = self.name.iter().enumerate().map(|(at, name)| Row {
            name: name.trim(),
            economic: self.economic[at].trim(),
            kind: PartyKind::parse(&self.kind[at]).unwrap_or(PartyKind::Person),
            scheme: Scheme::parse(&self.scheme[at]),
            identifier: self.identifier[at].trim(),
            voting: self.voting[at].trim(),
            target: self.target[at].trim(),
            directness: Directness::parse(&self.directness[at]).unwrap_or(Directness::Direct),
            complete: self.complete[at] == "true",
            note: self.note[at].trim(),
        });
        let filled = |row: &Row<'_>| {
            let said = [row.name, row.economic, row.identifier, row.voting, row.target, row.note];
            said.iter().any(|text| !text.is_empty())
        };
        Ok(rows.filter(filled).collect())
    }

    /// The table these rows describe. A draft may still lack the share of someone.
    pub fn table(&self, subject: &str, draft: bool) -> Result<Table> {
        let rows = self.rows()?;
        let mut parties: Vec<Party> = Vec::new();
        let mut holders = Vec::new();
        for row in &rows {
            holders.push(place(&mut parties, row)?);
        }
        let mut holdings = Vec::new();
        for (row, holder) in rows.iter().zip(holders) {
            let target = company(&parties, row.target, subject)?;
            for (measure, share) in
                [(Measure::Economic, row.economic), (Measure::Voting, row.voting)]
            {
                if share.is_empty() {
                    continue;
                }
                let percentage = Percentage::parse(share).map_err(|code| {
                    let name = row.name;
                    unclear(code, format!("Revisa el porcentaje de {name}. Va de 0 a 100 y admite cuatro decimales."))
                })?;
                holdings.push(Holding {
                    holder: holder.clone(),
                    target: target.clone(),
                    directness: row.directness,
                    measure,
                    percentage,
                    note: Str::clip(row.note),
                });
            }
            if !draft && row.economic.is_empty() && row.voting.is_empty() {
                let why = format!("Escribe qué porcentaje tiene {}.", row.name);
                return Err(unclear("OWNERSHIP_PERCENTAGE_REQUIRED", why));
            }
        }
        let long =
            |_| unclear("LIST_TOO_LONG", "Traza guarda hasta 100 dueños y 200 participaciones.");
        Ok(Table {
            parties: List::new(parties).map_err(long)?,
            holdings: List::new(holdings).map_err(long)?,
        })
    }
}

/// Finds the person or company of a row among the known ones, or adds it.
fn place(parties: &mut Vec<Party>, row: &Row<'_>) -> Result<Slug> {
    if row.name.is_empty() {
        return Err(unclear(
            "OWNERSHIP_NAME_REQUIRED",
            "Escribe el nombre de cada dueño, o quita la fila.",
        ));
    }
    let identified = row.scheme.is_some();
    if identified == row.identifier.is_empty() {
        let why =
            format!("Escribe el documento y el número de {}, o deja los dos vacíos.", row.name);
        return Err(unclear("OWNERSHIP_IDENTIFIER_INCOMPLETE", why));
    }
    let too_long = |code| Error::refused(None, "REQUEST_VALIDATION_FAILED", code);
    let value = if identified { Some(Str::new(row.identifier).map_err(too_long)?) } else { None };
    let same = |party: &&mut Party| match (&party.identifier_value, &value) {
        (Some(known), Some(value)) => known == value && party.identifier_scheme == row.scheme,
        _ => fold(&party.name) == fold(row.name),
    };
    if let Some(party) = parties.iter_mut().find(same) {
        if party.kind != row.kind {
            let why = format!("{} está como persona en una fila y como empresa en otra.", row.name);
            return Err(unclear("OWNERSHIP_PARTY_DUPLICATE", why));
        }
        if party.identifier_value.is_none() {
            party.identifier_value = value;
            party.identifier_scheme = row.scheme;
        }
        // One row is enough to say that the list of its owners is complete.
        party.chain_complete = party.chain_complete.map(|complete| complete || row.complete);
        return Ok(party.party_id.clone());
    }
    let taken: Vec<_> = parties.iter().map(|party| party.party_id.clone()).collect();
    let party_id = Slug::from_label(row.name, &taken);
    parties.push(Party {
        party_id: party_id.clone(),
        kind: row.kind,
        name: Str::new(row.name).map_err(too_long)?,
        identifier_scheme: row.scheme,
        identifier_value: value,
        chain_complete: (row.kind == PartyKind::Entity).then_some(row.complete),
    });
    Ok(party_id)
}

/// The company a share belongs to. Nothing written means the one the form is about.
fn company(parties: &[Party], name: &str, subject: &str) -> Result<Option<Slug>> {
    if name.is_empty() || fold(name) == fold(subject) {
        return Ok(None);
    }
    let found = parties.iter().find(|party| fold(&party.name) == fold(name));
    found.map(|party| Some(party.party_id.clone())).ok_or_else(|| {
        let why =
            format!("«{name}» no está en la lista. Agrega una fila que diga qué parte tiene.");
        unclear("OWNERSHIP_PARTY_UNKNOWN", why)
    })
}

/// A row to show again: what someone holds of one company.
#[derive(Clone)]
struct Filled<'a> {
    party: &'a Party,
    target: Option<&'a Party>,
    directness: Directness,
    economic: Option<Percentage>,
    voting: Option<Percentage>,
    note: &'a str,
}

fn filled(table: &Table) -> Vec<Filled<'_>> {
    let mut rows: Vec<Filled<'_>> = Vec::new();
    for held in &table.holdings {
        let Some(party) = table.party(&held.holder) else { continue };
        let target = held.target.as_ref().and_then(|target| table.party(target));
        let free = |row: &Filled<'_>| {
            let share = if held.measure == Measure::Economic { row.economic } else { row.voting };
            row.party == party
                && row.target == target
                && row.directness == held.directness
                && row.note == &*held.note
                && share.is_none()
        };
        let at = rows.iter().position(free).unwrap_or_else(|| {
            rows.push(Filled {
                party,
                target,
                directness: held.directness,
                economic: None,
                voting: None,
                note: &held.note,
            });
            rows.len() - 1
        });
        match held.measure {
            Measure::Economic => rows[at].economic = Some(held.percentage),
            Measure::Voting => rows[at].voting = Some(held.percentage),
        }
    }
    for party in &table.parties {
        if !rows.iter().any(|row| row.party == party) {
            rows.push(Filled {
                party,
                target: None,
                directness: Directness::Direct,
                economic: None,
                voting: None,
                note: "",
            });
        }
    }
    rows
}

/// The editable rows, or a blank one to begin. Without the script there are more, because nothing
/// can add them.
pub(super) fn editor(table: &Table) -> Html {
    let rows = filled(table);
    let companies = table.parties.iter().filter(|party| party.kind == PartyKind::Entity);
    let companies: Vec<_> = companies.map(|party| party.name.to_string()).collect();
    let row = |item: Option<&Filled<'_>>| row(item, &companies);
    html! {
        fieldset {
            legend.sr { "Lista de dueños" }
            div.stack {
                div.stack id="duenos" {
                    template { (row(None)) }
                    @for item in &rows { (row(Some(item))) }
                    @if rows.is_empty() { (row(None)) }
                    noscript { (row(None)) (row(None)) }
                }
                div { button.btn.small type="button" data-add="#duenos" { "Agregar otro dueño" } }
            }
        }
    }
}

/// `33,5`, as people write it.
fn share(value: Option<Percentage>) -> Option<String> {
    value.map(|value| value.value().normalize().to_string().replace('.', ","))
}

fn row(item: Option<&Filled<'_>>, companies: &[String]) -> Html {
    let party = item.map(|item| item.party);
    let kind = party.map_or(PartyKind::Person, |party| party.kind);
    let complete = party.and_then(|party| party.chain_complete).unwrap_or(false);
    let directness = item.map_or(Directness::Direct, |item| item.directness);
    let detailed = item.is_some_and(|item| {
        let plain = item.target.is_none()
            && item.voting.is_none()
            && item.note.is_empty()
            && directness == Directness::Direct;
        !plain || complete
    });
    let listed = ui::choices([("false", "No, o no lo sé"), ("true", "Sí, están todos")]);
    html! {
        div.fields data-item {
            div.cols style="--col:10rem" {
                (ui::text("name[]", "Nombre").maybe(party.map(|party| &party.name)).max(300))
                (ui::select("kind[]", "Qué es", options!(PartyKind)).value(kind))
            }
            div.cols style="--col:10rem" {
                (ui::decimal("economic[]", "Participación (%)").maybe(share(item.and_then(|item| item.economic))).max(12))
                (ui::select("scheme[]", "Documento", options!(Scheme)).optional().placeholder("Sin documento")
                    .maybe(party.and_then(|party| party.identifier_scheme)))
                (ui::text("identifier[]", "Número").optional().max(64)
                    .maybe(party.and_then(|party| party.identifier_value.as_ref())))
            }
            details.more open[detailed] {
                summary { "De qué empresa, votos y notas" }
                div.fields {
                    (ui::text("target[]", "De qué empresa es dueño").optional().max(300)
                        .maybe(item.and_then(|item| item.target).map(|target| &target.name))
                        .suggest(companies.iter().cloned())
                        .hint("Solo si es de otra empresa de esta lista. Escribe su nombre igual."))
                    div.cols style="--col:12rem" {
                    (ui::decimal("voting[]", "Votos (%)").optional().max(12)
                        .maybe(share(item.and_then(|item| item.voting))))
                    (ui::select("directness[]", "Cómo la tiene", options!(Directness)).value(directness))
                    (ui::select("complete[]", "Si es una empresa, ¿están aquí todos sus dueños?", listed).value(complete))
                    (ui::text("note[]", "Nota").optional().max(500).maybe(item.map(|item| item.note)))
                    }
                }
            }
            div { button.btn.small type="button" data-remove { "Quitar este dueño" } }
        }
    }
}
