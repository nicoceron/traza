//! What leaves with a workspace: its cases and what was decided, by the names they have.

use traza_db::{Names, Tx};
use traza_kit::{Result, fmt, time};
use traza_web::{App, Keeper, Keepsake, Listing, Obstacle};

use crate::{
    Cases, WorkFilter,
    folder::VISIBLE,
    work::{EvidenceKind, Revision},
};

/// Cases read at a time, and comparisons of identity.
const SOME: usize = 50;
const FEW: usize = 20;

const CASE: &[&str] = &[
    "Caso",
    "Tipo",
    "Pregunta",
    "Estado",
    "Responsable",
    "Razón de la decisión",
    "Decidió",
    "Fecha de la decisión",
    "Versión",
    "Último cambio",
    "Lo cambió",
];
const EVIDENCE: &[&str] = &["Caso", "Tipo", "Evidencia", "Vista el", "Huella SHA-256"];
const TASK: &[&str] = &["Caso", "Tarea", "Responsable", "Para el", "Estado", "Respuesta"];

pub struct Kept;

/// Every case that can be opened, by its name, last changed first.
pub fn shown(tx: &Tx) -> Result<Vec<(String, String)>> {
    let sql = format!(
        "SELECT c.case_id, c.title FROM cases_case c WHERE c.tenant_id = ? AND {VISIBLE}
         ORDER BY c.updated_at DESC, c.case_id"
    );
    tx.all(&sql, [tx.tenant()?], |row| Ok((row.get(0)?, row.get(1)?)))
}

/// Goes through the newest version of every case that can be opened.
pub fn each(tx: &Tx, cases: &Cases, mut visit: impl FnMut(Revision) -> Result<()>) -> Result<()> {
    let mut cursor: Option<String> = None;
    loop {
        let page = cases.revisions(tx, &WorkFilter::default(), cursor.as_deref(), SOME)?;
        page.items.into_iter().try_for_each(&mut visit)?;
        match page.next_cursor {
            Some(next) => cursor = Some(next),
            None => return Ok(()),
        }
    }
}

impl Keeper for Kept {
    fn names(&self, app: &App, tx: &Tx) -> Result<Vec<Keepsake>> {
        let cases = shown(tx)?;
        let cases =
            cases.into_iter().map(|(id, title)| Keepsake::page(format!("/cases/{id}"), title));
        let policies: Vec<(String, String)> = tx.all(
            "SELECT policy_id, payload_json ->> '$.content.name' FROM review_policy_revision
             WHERE tenant_id = ? AND status = 'published'
             GROUP BY policy_id HAVING revision = max(revision)",
            [tx.tenant()?],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )?;
        let policies =
            policies.into_iter().map(|(id, name)| Keepsake::page(format!("/policies/{id}"), name));
        let mut names: Vec<Keepsake> = cases.chain(policies).collect();
        let mut cursor: Option<String> = None;
        loop {
            let page = app.get::<Cases>().every_mapping(tx, None, cursor.as_deref(), FEW)?;
            names.extend(page.items.iter().map(|view| {
                Keepsake::page(format!("/identity/{}", view.record.mapping_id), view.title())
            }));
            match page.next_cursor {
                Some(next) => cursor = Some(next),
                None => return Ok(names),
            }
        }
    }

    fn lists(&self, app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let names = tx.names()?;
        let (mut cases, mut proofs, mut pending) = (Vec::new(), Vec::new(), Vec::new());
        each(tx, app.get::<Cases>(), |work| {
            cases.push(case(&work, &names));
            proofs.extend(evidence(&work));
            pending.extend(tasks(&work, &names));
            Ok(())
        })?;
        Ok(vec![
            Listing { name: "casos", one: "caso", columns: CASE, rows: cases },
            Listing { name: "evidencias", one: "evidencia", columns: EVIDENCE, rows: proofs },
            Listing { name: "tareas", one: "tarea", columns: TASK, rows: pending },
        ])
    }

    /// An order to keep a case is there so that nobody erases it.
    fn obstacles(&self, _app: &App, tx: &Tx) -> Result<Vec<Obstacle>> {
        let held = tx.count(
            "SELECT count(DISTINCT case_id) FROM lifecycle_hold
             WHERE tenant_id = ? AND released_at IS NULL",
            [tx.tenant()?],
        )?;
        let text = match held {
            0 => return Ok(Vec::new()),
            1 => "Un caso tiene una orden de conservar. Mientras siga activa no se puede borrar."
                .into(),
            _ => format!(
                "{} tienen una orden de conservar. Mientras sigan activas no se pueden borrar.",
                fmt::count(held, "caso", "casos")
            ),
        };
        let (href, action) = ("/lifecycle?estado=con_orden".into(), "Ver las órdenes");
        Ok(vec![Obstacle { text, href, action }])
    }
}

fn case(work: &Revision, names: &Names) -> Vec<String> {
    let decision = &work.content.decision;
    vec![
        work.title.to_string(),
        work.kind.label().into(),
        work.content.scope.question.to_string(),
        work.status().1.into(),
        names.of(&work.content.owner).into(),
        decision.rationale.to_string(),
        work.decision_by.as_ref().map(|person| names.of(person).to_owned()).unwrap_or_default(),
        work.decision_at.map(time::moment).unwrap_or_default(),
        work.revision.to_string(),
        time::moment(work.updated_at),
        names.of(&work.updated_by).into(),
    ]
}

fn evidence(work: &Revision) -> impl Iterator<Item = Vec<String>> {
    let kept = work.evidence.iter().filter(|item| item.kind != EvidenceKind::Policy);
    kept.map(|item| {
        vec![
            work.title.to_string(),
            item.kind.label().into(),
            item.title(),
            time::moment(item.observed_at),
            item.sha256.to_string(),
        ]
    })
}

fn tasks(work: &Revision, names: &Names) -> impl Iterator<Item = Vec<String>> {
    work.content.tasks.iter().map(|task| {
        vec![
            work.title.to_string(),
            task.title.to_string(),
            names.of(&task.owner).into(),
            task.due_date.map(|day| day.to_string()).unwrap_or_default(),
            task.status.label().into(),
            task.receipt.to_string(),
        ]
    })
}
