//! What a comparison with own lists does to a case: evidence, checks, and the need to compare
//! again when the list changes.

use std::collections::HashMap;

use chrono::NaiveDate;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use traza_cases::{
    Draft,
    folder::VISIBLE,
    policy::{self, Collection, PolicyCheck, Requirement},
    work::{
        Content, Decision, Evidence, EvidenceKind, Kind, Processing, Provenance, ReviewCheck,
        Revision, Task,
    },
};
use traza_db::Tx;
use traza_kit::{At, Error, Identifier, List, Result, Text, choice, digest};

use super::{
    matching::{self, Match, Subject},
    model::{ListStatus, PrivateList, mask},
    store,
};

choice! {
    /// Whether what a case knows about a list still holds.
    pub enum UseState {
        Current = "current" => "Al día",
        Superseded = "superseded" => "La lista cambió, vuelve a comparar",
        Retired = "list_retired" => "La lista se retiró",
        Expired = "list_expired" => "Terminó el plazo para conservar la lista",
        Overdue = "review_overdue" => "Nadie ha revisado la lista a tiempo",
        EntryExpired = "entry_expired" => "Venció la entrada que coincidía",
        OwnerUnavailable = "owner_unavailable" => "El responsable de la lista ya no tiene acceso",
    }
}

/// One check of a case that rests on a list.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ListUse {
    pub check_id: Identifier,
    pub list_id: Identifier,
    pub required: bool,
    pub used_version: i64,
    pub current_version: i64,
    pub state: UseState,
}

/// Checks of the pinned policy that a private list answers.
pub fn rules(work: &Revision) -> Result<Vec<PolicyCheck>> {
    let policy = policy::pinned(&work.evidence)?;
    let checks = policy.map(|policy| policy.content.checks.into_vec()).unwrap_or_default();
    let applies = |rule: &PolicyCheck| {
        rule.collection == Collection::PrivateList && rule.requirement != Requirement::NotApplicable
    };
    Ok(checks.into_iter().filter(applies).collect())
}

fn mismatch() -> Error {
    Error::invalid(
        "PRIVATE_LIST_SUBJECT_MISMATCH",
        "Los datos de la empresa cambiaron. Actualiza su información del directorio antes de comparar.",
    )
}

/// Refuses a case that no list can answer.
pub fn comparable(work: &Revision) -> Result<()> {
    if work.kind == Kind::Relationship && !rules(work)?.is_empty() {
        return Ok(());
    }
    Err(Error::invalid(
        "WORK_POLICY_NO_PRIVATE_LISTS",
        "La política de este caso no pide comparar con ninguna de tus listas.",
    ))
}

/// The one directory observation of the company, if the case has exactly one.
fn observed(work: &Revision) -> Result<&Evidence> {
    let mut found = work.evidence.iter().filter(|item| item.kind == EvidenceKind::Directory);
    match (found.next(), found.next()) {
        (Some(item), None) => Ok(item),
        _ => Err(mismatch()),
    }
}

/// The NIT the case itself keeps, for sources that publish it whole.
fn own_nit(item: &Evidence) -> Option<String> {
    let written = ["nit_base", "tax_id", "nit"].iter().find_map(|field| item.text(field))?;
    traza_kit::nit::parse(written).map(|nit| nit.base)
}

/// The company whose whole NIT has to be looked up, when the case only keeps its last digits.
pub fn company(work: &Revision) -> Result<Option<Identifier>> {
    let item = observed(work)?;
    if own_nit(item).is_some() {
        return Ok(None);
    }
    Identifier::new(item.source_identity.as_str()).map(Some).map_err(|_| mismatch())
}

/// The company of the case as its directory evidence has it.
fn subject(work: &Revision, nit: Option<&str>) -> Result<Subject> {
    let item = observed(work)?;
    let name = item.text("name").ok_or_else(mismatch)?;
    let id = Identifier::new(item.source_identity.as_str()).map_err(|_| mismatch())?;
    let kept = item.text("identifier_masked");
    let looked_up = nit.and_then(traza_kit::nit::parse).map(|nit| nit.base);
    let Some(base) = looked_up.or_else(|| own_nit(item)) else {
        let mut subject = Subject::named(id, name);
        subject.masked = kept.map(str::to_owned);
        return Ok(subject);
    };
    // The number comes from the directory a moment ago; the case keeps only its last digits.
    if kept.is_some_and(|kept| kept != mask(&base)) {
        return Err(mismatch());
    }
    let digit = item.text("check_digit");
    let subject = Subject::company(id, name, &base, digit.is_some());
    if digit.is_some() && subject.check_digit.as_deref() != digit {
        return Err(mismatch());
    }
    Ok(subject)
}

/// Whether two answers say something different to the person who reviews them.
fn meaning(item: &Evidence) -> Value {
    let mut found: Vec<_> = item.payload["candidates"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|candidate| candidate["entry_sha256"].as_str())
        .collect();
    found.sort_unstable();
    let overdue = &item.payload["list"]["review_overdue"];
    json!([item.source_revision, item.payload["status"], found, overdue])
}

fn evidence(found: &Match, now: At) -> Result<Evidence> {
    let identity = format!("{}:{}", found.subject.subject_id, found.list.list_id);
    let (_, _, complete) = found.reading();
    let payload = serde_json::to_value(found)?;
    Evidence::new(
        EvidenceKind::PrivateList,
        &identity,
        &found.source_revision(),
        &payload,
        complete,
        now,
    )
}

/// The next version of a case after comparing it with every list its policy names.
///
/// `nit` is the number of the company, looked up for this and never kept. Nothing is saved
/// here.
pub fn compose(tx: &Tx, work: &Revision, nit: Option<&str>) -> Result<Draft> {
    comparable(work)?;
    let mut draft = Draft::from(work);
    add(tx, work, &mut draft, nit)?;
    Ok(draft)
}

/// The same on top of other changes, such as what the official lists just answered.
pub fn add(tx: &Tx, work: &Revision, draft: &mut Draft, nit: Option<&str>) -> Result<()> {
    let rules = rules(work)?;
    let subject = subject(work, nit)?;
    let lists: Vec<_> = rules.iter().map(|rule| rule.source_id.clone()).collect();
    let found = matching::check(tx, &subject, Some(&lists))?;
    let mut changed = false;
    for (rule, found) in rules.iter().zip(&found) {
        let item = evidence(found, tx.now())?;
        let old = work.evidence(&item.evidence_id);
        let same = old.is_some_and(|old| meaning(old) == meaning(&item));
        changed |= !same;
        place(draft, rule, found, &item, same)?;
        if let (Some(old), false) = (old, same) {
            leave_task(draft, found, old, &item)?;
            draft.reopened = Some("PRIVATE_LIST_EVIDENCE_CHANGED".into());
        }
        draft.keep(item);
    }
    if changed {
        draft.content.decision = Decision::default();
    }
    Ok(())
}

/// Puts the answer in its check. What a person concluded stays only if the answer is the same.
fn place(
    draft: &mut Draft,
    rule: &PolicyCheck,
    found: &Match,
    item: &Evidence,
    same: bool,
) -> Result<()> {
    let (execution, outcome, _) = found.reading();
    let mut check = ReviewCheck::new(
        rule.check_id.clone(),
        Text::clip(&rule.label),
        rule.requirement == Requirement::Required,
    );
    check.execution = execution;
    check.outcome = outcome;
    check.provenance = Provenance::Customer;
    check.processing = Processing::Calculated;
    check.evidence_ids = List::new(vec![item.evidence_id.clone()]).map_err(Error::internal)?;
    check.rationale = traza_kit::Note::clip(&rule.rationale);
    let checks = draft.content.checks.as_mut_slice();
    match checks.iter_mut().find(|check| check.check_id == rule.check_id) {
        Some(old) if same && *old.evidence_ids == [item.evidence_id.clone()] => {}
        Some(old) => *old = check,
        None => draft.content.checks.try_push(check).map_err(|_| {
            Error::invalid("WORK_ITEM_LIMIT", "El caso ya tiene el máximo de verificaciones.")
        })?,
    }
    Ok(())
}

fn leave_task(draft: &mut Draft, found: &Match, old: &Evidence, new: &Evidence) -> Result<()> {
    let parts =
        json!([new.evidence_id, old.source_revision, new.source_revision, found.status.as_str()]);
    let id = Identifier::new(format!("private-list-{}", &digest(&parts)[..32]))
        .map_err(Error::internal)?;
    if draft.content.task(&id).is_some() {
        return Ok(());
    }
    let title = format!("Revisar cambio en la lista propia {}", found.list.name);
    let mut task = Task::new(id, Text::clip(title), draft.content.owner.clone());
    task.evidence_ids = List::new(vec![new.evidence_id.clone()]).map_err(Error::internal)?;
    draft
        .content
        .tasks
        .try_push(task)
        .map_err(|_| Error::invalid("WORK_ITEM_LIMIT", "El caso ya tiene el máximo de tareas."))
}

/// Every check with the comparison it rests on.
pub fn linked<'a>(
    content: &'a Content,
    evidence: &'a [Evidence],
) -> impl Iterator<Item = (&'a ReviewCheck, &'a Evidence)> {
    content.checks.iter().flat_map(move |check| {
        let of_lists = |item: &&Evidence| item.kind == EvidenceKind::PrivateList;
        let named = check.evidence_ids.iter();
        named
            .filter_map(move |id| evidence.iter().find(|item| item.evidence_id == *id))
            .filter(of_lists)
            .map(move |item| (check, item))
    })
}

/// Which list and version a comparison used.
fn used(item: &Evidence) -> Option<(&str, i64)> {
    let list = item.payload.get("list")?;
    Some((list["list_id"].as_str()?, list["version"].as_i64()?))
}

fn state(tx: &Tx, card: &PrivateList, version: i64, valid_until: Option<At>) -> Result<UseState> {
    let today: NaiveDate = tx.now().date();
    Ok(if card.status == ListStatus::Retired {
        UseState::Retired
    } else if card.expired(today) {
        UseState::Expired
    } else if !store::owner_available(tx, card)? {
        UseState::OwnerUnavailable
    } else if version != card.content_version {
        UseState::Superseded
    } else if card.overdue(today) {
        UseState::Overdue
    } else if valid_until.is_some_and(|until| until <= tx.now()) {
        UseState::EntryExpired
    } else {
        UseState::Current
    })
}

/// Whether each comparison of a case still holds against the lists as they are now.
pub fn uses(tx: &Tx, content: &Content, evidence: &[Evidence]) -> Result<Vec<ListUse>> {
    let mut cards: HashMap<String, PrivateList> = HashMap::new();
    let mut uses = Vec::new();
    for (check, item) in linked(content, evidence) {
        let (list, version) = used(item).ok_or_else(store::damaged)?;
        if !cards.contains_key(list) {
            cards.insert(list.to_owned(), store::card(tx, list, None)?);
        }
        let card = &cards[list];
        let until = item.text("valid_until").and_then(At::parse);
        uses.push(ListUse {
            check_id: check.check_id.clone(),
            list_id: card.list_id.clone(),
            required: check.required,
            used_version: version,
            current_version: card.content_version,
            state: state(tx, card, version, until)?,
        });
    }
    Ok(uses)
}

/// Remembers which version each check of a case rests on, in the same step that saves it.
pub fn remember(tx: &Tx, work: &Revision) -> Result<()> {
    for (check, item) in linked(&work.content, &work.evidence) {
        let (list, version) = used(item).ok_or_else(store::damaged)?;
        tx.run(
            "INSERT INTO private_list_case_use VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                work.tenant_id.as_str(),
                work.case_id.as_str(),
                work.revision,
                check.check_id.as_str(),
                list,
                version,
                check.required,
                item.evidence_id.as_str(),
                item.sha256.as_str(),
                item.text("valid_until"),
            ),
        )?;
    }
    Ok(())
}

/// A check of the policy says exactly what its comparison says.
pub fn guard(draft: &Draft) -> Result<()> {
    let policy = policy::pinned(&draft.evidence)?;
    let rules = policy.iter().flat_map(|policy| policy.content.checks.iter());
    for rule in rules.filter(|rule| rule.collection == Collection::PrivateList) {
        let Some(check) = draft.content.find_check(&rule.check_id) else { continue };
        if check.evidence_ids.is_empty() {
            continue;
        }
        let items: Vec<_> = check
            .evidence_ids
            .iter()
            .filter_map(|id| draft.evidence.iter().find(|item| item.evidence_id == *id))
            .collect();
        let faithful = match items.as_slice() {
            [item] if item.kind == EvidenceKind::PrivateList => {
                let found: Option<Match> =
                    serde_json::from_value(Value::Object(item.payload.clone())).ok();
                found.is_some_and(|found| {
                    found.list.list_id == rule.source_id
                        && found.reading() == (check.execution, check.outcome, item.complete)
                        && check.provenance == Provenance::Customer
                })
            }
            _ => false,
        };
        if !faithful {
            return Err(Error::invalid(
                "WORK_POLICY_CHECK_INVALID",
                "El resultado de una comparación con tus listas no se cambia a mano. Vuelve a comparar.",
            )
            .with("check", rule.check_id.as_str()));
        }
    }
    Ok(())
}

/// A case whose newest version rests on a list.
#[derive(Debug, Clone, Serialize)]
pub struct CaseUse {
    pub case_id: Identifier,
    pub case_revision: i64,
    pub title: String,
    pub check_id: Identifier,
    pub required: bool,
    pub used_version: i64,
    pub state: UseState,
    /// Only for the page, because two cases may have the same title.
    #[serde(skip)]
    pub changed_at: Option<At>,
}

#[derive(Debug, Clone, Serialize)]
pub struct CaseUses {
    pub list_id: Identifier,
    pub current_version: i64,
    pub items: Vec<CaseUse>,
    pub next_cursor: Option<String>,
}

/// Which of the cases to bring: those after one, or a page of them.
#[derive(Default)]
struct Place<'a> {
    after: (&'a str, &'a str),
    skip: usize,
    limit: usize,
}

/// Cases a person may open that were compared with the list, and how many there are in all.
/// With `stale`, only the ones whose comparison no longer holds.
fn compared(
    tx: &Tx,
    card: &PrivateList,
    stale: bool,
    order: &str,
    place: Place,
) -> Result<(Vec<CaseUse>, i64)> {
    let tenant = store::scope(tx, "private_list:read")?;
    tx.require("case:read")?;
    let whole = state(tx, card, card.content_version, None)? != UseState::Current;
    let rows = tx.all(
        &format!(
            "SELECT u.case_id, c.title, u.check_id, u.case_revision, u.required, u.list_version,
                u.valid_until, c.updated_at, count(*) OVER ()
             FROM private_list_case_use u
             JOIN cases_case c ON c.tenant_id = u.tenant_id AND c.case_id = u.case_id
             WHERE u.tenant_id = ?1 AND u.list_id = ?2 AND {VISIBLE}
               AND u.case_revision = (SELECT MAX(w.revision) FROM work_revision w
                 WHERE w.tenant_id = u.tenant_id AND w.case_id = u.case_id)
               AND (?3 OR u.list_version <> ?4 OR (u.valid_until IS NOT NULL
                 AND cpdi_utc_deadline(u.valid_until) <= cpdi_utc_deadline(?5)))
               AND (u.case_id, u.check_id) > (?6, ?7)
             ORDER BY {order} LIMIT ?8 OFFSET ?9"
        ),
        (
            tenant,
            card.list_id.as_str(),
            whole || !stale,
            card.content_version,
            tx.now(),
            place.after.0,
            place.after.1,
            store::int(place.limit),
            store::int(place.skip),
        ),
        |row| {
            let text = |at| row.get::<_, String>(at);
            let holds = (row.get(3)?, row.get(4)?, row.get(5)?, row.get::<_, Option<String>>(6)?);
            let total = row.get::<_, i64>(8)?;
            Ok(((text(0)?, text(1)?, text(2)?), holds, row.get(7)?, total))
        },
    )?;
    let total = rows.first().map_or(0, |row| row.3);
    let id = |text: String| Identifier::new(text).map_err(Error::internal);
    let cases = rows.into_iter().map(|((case, title, check), holds, changed_at, _)| {
        let (case_revision, required, used_version, until) = holds;
        let until = until.as_deref().and_then(At::parse);
        Ok(CaseUse {
            case_id: id(case)?,
            case_revision,
            title,
            check_id: id(check)?,
            required,
            used_version,
            state: state(tx, card, used_version, until)?,
            changed_at,
        })
    });
    Ok((cases.collect::<Result<_>>()?, total))
}

/// The cases in the order the contract publishes.
pub fn cases(tx: &Tx, list: &str, stale: bool, cursor: &str, limit: usize) -> Result<CaseUses> {
    store::scope(tx, "private_list:read")?;
    let card = store::card(tx, list, None)?;
    let after = match cursor.split_once('|') {
        Some(after) => after,
        None if cursor.is_empty() => ("", ""),
        None => {
            return Err(Error::invalid("CURSOR_INVALID", "La página solicitada no es válida."));
        }
    };
    let place = Place { after, limit: limit + 1, ..Place::default() };
    let (mut items, _) = compared(tx, &card, stale, "u.case_id, u.check_id", place)?;
    let more = items.len() > limit;
    items.truncate(limit);
    let last = items.last().filter(|_| more);
    Ok(CaseUses {
        next_cursor: last.map(|item| format!("{}|{}", item.case_id, item.check_id)),
        current_version: card.content_version,
        list_id: card.list_id,
        items,
    })
}

/// The same cases for people: a numbered page, first the ones that changed last.
pub fn recent(
    tx: &Tx,
    list: &str,
    stale: bool,
    page: usize,
    limit: usize,
) -> Result<(Vec<CaseUse>, i64)> {
    store::scope(tx, "private_list:read")?;
    let card = store::card(tx, list, None)?;
    let skip = page.saturating_sub(1).saturating_mul(limit);
    let place = Place { skip, limit, ..Place::default() };
    compared(tx, &card, stale, "c.updated_at DESC, u.case_id, u.check_id", place)
}
