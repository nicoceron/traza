//! A scenario that is already in a case: finding it, showing it with the ones around it and
//! opening it to correct it.

use std::fmt;

use serde::Deserialize;
use traza_cases::{
    Cases, WorkFilter,
    work::{EvidenceKind, Revision},
};
use traza_db::Tx;
use traza_kit::{At, Digest, Error, Identifier, Result, Str, time::moment, unchecked};
use traza_web::{
    Caller, Html, Page, Response, html, redirect,
    ui::{self, Item, Tone},
};

use super::{compare, page, result, typed::Typed, words};
use crate::{
    address,
    brief::ADD,
    scenario::{
        Evaluation, Scenario, evaluate,
        work::{self, Comparison, EditPreview, Selected, Selector},
    },
    ui::{notice, saved::scenarios as drawn},
};

/// Versions of a case that are searched for other scenarios.
const VERSIONS: usize = 20;
/// Cases with scenarios a list shows.
const RECENT: usize = 50;

/// A kept scenario as a page names it: `case@revision@evidence`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reference {
    pub case: String,
    pub revision: i64,
    pub evidence: String,
}

impl fmt::Display for Reference {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}@{}@{}", self.case, self.revision, self.evidence)
    }
}

pub fn invalid() -> Error {
    Error::invalid(
        "SCENARIO_SELECTION_INVALID",
        "La selección de escenario no es válida. Ábrelo desde su caso o desde la lista de escenarios.",
    )
}

impl Reference {
    pub fn parse(text: &str) -> Result<Self> {
        let mut parts = text.splitn(3, '@');
        let mut next = || parts.next().filter(|part| !part.is_empty()).ok_or_else(invalid);
        let (case, revision) = (next()?.to_owned(), next()?.parse().map_err(|_| invalid())?);
        Ok(Self { case, revision, evidence: next()?.to_owned() })
    }

    /// Reads the scenario again and checks its calculation.
    pub fn open(self, tx: &Tx, cases: &Cases) -> Result<Kept> {
        let work = cases.get(tx, &self.case, Some(self.revision))?;
        let selector = Selector::of(&work).find(|one| *one.evidence_id == *self.evidence);
        let selector = selector.ok_or_else(|| {
            Error::missing("SCENARIO_NOT_FOUND", "Ese escenario ya no está en el caso.")
        })?;
        Kept::read(tx, cases, self, selector)
    }

    /// The same scenario in the newest version of its case, or here when the case dropped it.
    fn newest(self, tx: &Tx, cases: &Cases) -> Result<Kept> {
        let kept = self.open(tx, cases)?;
        match &kept.current {
            Some(current) if *current != kept.reference => current.clone().open(tx, cases),
            _ => Ok(kept),
        }
    }
}

/// A scenario read from its case and calculated again.
pub struct Kept {
    pub reference: Reference,
    pub selector: Selector,
    pub selected: Selected,
    /// The same one in the newest version of its case. `None` when the case dropped it.
    pub current: Option<Reference>,
}

impl Kept {
    fn read(tx: &Tx, cases: &Cases, reference: Reference, selector: Selector) -> Result<Self> {
        let selected = work::selected(tx, cases, &reference.case, &selector)?;
        let head = cases.get(tx, &reference.case, None)?;
        let still = head.evidence(&selector.evidence_id).is_some();
        let current = still.then(|| Reference { revision: head.revision, ..reference.clone() });
        Ok(Self { reference, selector, selected, current })
    }

    /// Address of its page.
    pub fn href(&self) -> String {
        self.selector.href(&self.selected.work.tenant_id, &self.reference.case)
    }
}

/// A scenario of a list, as its case says it, without calculating it again.
pub struct Found {
    pub reference: Reference,
    /// Whether the newest version of the case still has it.
    current: bool,
    pub href: String,
    pub case: String,
    pub at: At,
    pub result: Evaluation,
}

/// The scenarios of a case version that this version of Traza can read. `newest` is the last
/// version of the case.
fn found(work: &Revision, newest: i64) -> impl Iterator<Item = Found> + '_ {
    Selector::of(work).filter_map(move |selector| {
        let kept = work.evidence(&selector.evidence_id)?;
        let result = serde_json::from_value(serde_json::Value::Object(kept.payload.clone()));
        Some(Found {
            href: selector.href(&work.tenant_id, &work.case_id),
            reference: Reference {
                case: work.case_id.to_string(),
                revision: work.revision,
                evidence: selector.evidence_id.into_string(),
            },
            current: work.revision == newest,
            case: work.title.to_string(),
            at: work.updated_at,
            result: result.ok()?,
        })
    })
}

/// The scenarios of the cases this person can see, the latest first.
pub fn latest(tx: &Tx, cases: &Cases) -> Result<Vec<Found>> {
    let works = cases.holding(tx, EvidenceKind::Scenario, RECENT)?;
    Ok(works.iter().flat_map(|work| found(work, work.revision)).collect())
}

/// Every scenario the last versions of a case have had, each in the newest version that has it.
fn versions(tx: &Tx, cases: &Cases, case: &str) -> Result<Vec<Found>> {
    let filter = WorkFilter { case: Some(case.into()), ..WorkFilter::default() };
    let mut works = cases.revisions(tx, &filter, None, VERSIONS)?.items;
    works.sort_by_key(|work| std::cmp::Reverse(work.revision));
    let newest = works.first().map_or(0, |work| work.revision);
    let mut all: Vec<Found> = Vec::new();
    for one in works.iter().flat_map(|work| found(work, newest)) {
        if all.iter().all(|known| known.reference.evidence != one.reference.evidence) {
            all.push(one);
        }
    }
    Ok(all)
}

/// The address of a kept scenario, as cases, reports and the old application write it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    tenant: Option<String>,
    case_id: Option<String>,
    revision: Option<i64>,
    work_sha256: Option<String>,
    evidence_id: Option<String>,
    evidence_sha256: Option<String>,
}
unchecked!(Selection);

impl Selection {
    pub fn is_empty(&self) -> bool {
        let texts = [
            &self.tenant,
            &self.case_id,
            &self.work_sha256,
            &self.evidence_id,
            &self.evidence_sha256,
        ];
        self.revision.is_none() && texts.iter().all(|text| text.is_none())
    }

    /// The page of the scenario, only when the case still says exactly what the address says.
    pub fn show(self, caller: &Caller) -> Result<Page> {
        let given = |text: Option<String>| text.ok_or_else(invalid);
        let digest = |text| Digest::new(given(text)?).map_err(|_| invalid());
        let (tenant, case) = (given(self.tenant)?, given(self.case_id)?);
        let revision = self.revision.ok_or_else(invalid)?;
        let evidence = given(self.evidence_id)?;
        let selector = Selector {
            revision,
            work_sha256: digest(self.work_sha256)?,
            evidence_id: Identifier::new(&evidence).map_err(|_| invalid())?,
            evidence_sha256: digest(self.evidence_sha256)?,
        };
        if caller.viewer.tenant.as_ref() != Some(&tenant) {
            return Err(Error::forbidden(
                "SCENARIO_OTHER_WORKSPACE",
                "Esta selección pertenece a otro espacio. No se consultaron sus registros.",
            ));
        }
        let cases = caller.get::<Cases>();
        caller.read(|tx| {
            let reference = Reference { case, revision, evidence };
            show(caller, tx, cases, &Kept::read(tx, cases, reference, selector)?)
        })
    }
}

fn show(caller: &Caller, tx: &Tx, cases: &Cases, kept: &Kept) -> Result<Page> {
    let Selected { work, result } = &kept.selected;
    let names = tx.names()?;
    let case = format!("/cases/{}", work.case_id);
    let scenario = &result.request;
    let base = kept.current.as_ref().unwrap_or(&kept.reference).to_string();
    Ok(page(&*scenario.title)
        .lead(&*scenario.scope.question)
        .actions(html! {
            @if kept.current.is_some() && caller.can(ADD) {
                (ui::btn(&address("/scenarios/editar", &[("base", &base)]), "Corregir el escenario"))
            }
        })
        .body(html! {
            div.split {
                div.stack {
                    @if kept.current.is_none() {
                        (notice(
                            Tone::Warn,
                            "El caso ya no usa este escenario.",
                            "Alguien lo corrigió o lo cambió después. Aquí queda como estaba, para consultarlo y compararlo.",
                        ))
                    }
                    (drawn::headline(result))
                    (result::another(scenario, &html! {
                        (ui::hidden("escenario", serde_json::to_string(scenario)?))
                        (ui::hidden("base", &base))
                    }))
                    (drawn::details(result, |title| html! { h2 { (title) } }))
                }
                aside.stack {
                    section {
                        h2 { "Dónde está guardado" }
                        p { "En el caso " a href=(case) { (work.title) } "." }
                        p.muted {
                            "Versión " (work.revision) ", de " (names.of(&work.updated_by)) ", "
                            (moment(work.updated_at)) "."
                        }
                    }
                    (others(kept, &versions(tx, cases, &work.case_id)?))
                    (compare::beside(&kept.reference, &latest(tx, cases)?))
                    section {
                        h2 { "Empezar otro con estos datos" }
                        form method="post" action="/scenarios/datos" data-return {
                            (ui::hidden("escenario", serde_json::to_string(scenario)?))
                            button.btn type="submit" { "Copiar los datos" }
                        }
                    }
                }
            }
        }))
}

/// The other scenarios of the case, to open them or to put them beside this one.
fn others(kept: &Kept, versions: &[Found]) -> Html {
    let own = &kept.reference;
    let others = versions.iter().filter(|other| other.reference.evidence != own.evidence);
    let items: Vec<Item> = others
        .map(|other| {
            let scenario = &other.result.request;
            Item::new(&other.href, &*scenario.title)
                .body(words::result(scenario, &other.result.result))
                .meta(if other.current {
                    "Sigue en el caso".to_owned()
                } else {
                    format!("Estuvo hasta la versión {}", other.reference.revision)
                })
                .meta(html! { a href=(compare::href(&other.reference, own)) { "Comparar" } })
        })
        .collect();
    html! {
        @if !items.is_empty() {
            section { h2 { "Otros de este caso" } (ui::items(items)) }
        }
    }
}

/// From the evidence of a case to the page of its scenario.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InCase {
    caso: Str<1, 200>,
    escenario: Str<1, 200>,
}
unchecked!(InCase);

impl InCase {
    pub fn open(self, caller: &Caller) -> Result<Response> {
        let cases = caller.get::<Cases>();
        let href = caller.read(|tx| {
            let revision = cases.get(tx, &self.caso, None)?.revision;
            let (case, evidence) = (self.caso.into_string(), self.escenario.into_string());
            Ok(Reference { case, revision, evidence }.open(tx, cases)?.href())
        })?;
        Ok(redirect(href))
    }
}

/// The form with the numbers of a kept scenario, to correct them. One that its case dropped is
/// only shown, since nobody could save the correction.
pub fn edit(caller: &Caller, reference: &str) -> Result<Page> {
    caller.require(ADD)?;
    let cases = caller.get::<Cases>();
    caller.read(|tx| {
        let kept = Reference::parse(reference)?.newest(tx, cases)?;
        if kept.current.is_none() {
            return show(caller, tx, cases, &kept);
        }
        let base = kept.reference.to_string();
        super::form::sheet(&Typed::fill(&kept.selected.result.request), Some(&base), None)
    })
}

/// The result of corrected numbers beside the scenario they correct.
pub fn corrected(caller: &Caller, reference: &str, scenario: &Scenario) -> Result<Page> {
    let cases = caller.get::<Cases>();
    let (kept, comparison) = caller.read(|tx| {
        let kept = Reference::parse(reference)?.newest(tx, cases)?;
        let edit = EditPreview { baseline: kept.selector.clone(), scenario: scenario.clone() };
        let comparison: Comparison = work::preview(tx, cases, &kept.reference.case, &edit)?;
        Ok((kept, comparison))
    })?;
    result::page(caller, &evaluate(scenario)?, &result::Before::Kept(&kept, &comparison))
}
