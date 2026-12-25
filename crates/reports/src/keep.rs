//! What leaves with a workspace: the reports as they were issued and its private lists.

use traza_cases::keep::shown;
use traza_db::Tx;
use traza_kit::{Result, time};
use traza_web::{App, Keeper, Keepsake, Listing};

use crate::{
    files::Files,
    issued::{self, FileKind},
    lists::{
        self,
        model::{Entry, PrivateList},
        store,
    },
    ui::{genre, place, read::address},
};

const REPORT: &[&str] =
    &["Caso", "Informe", "Versión del caso", "Estado", "Emitido el", "Lo emitió"];
const ENTRY: &[&str] = &[
    "Lista",
    "Nombre",
    "NIT",
    "Categoría",
    "Otros nombres",
    "Vigente hasta",
    "Referencia interna",
    "Nota privada",
];

pub(crate) struct Kept;

impl Keeper for Kept {
    fn names(&self, _app: &App, tx: &Tx) -> Result<Vec<Keepsake>> {
        let mut names = Vec::new();
        for (case, _) in shown(tx)? {
            for report in issued::every(tx, &case)? {
                let (state, revision) = (&report.state, report.revision);
                let to = |part: &str| place(&case, &state.report_id, part);
                let named = format!("{}, versión {revision}", genre(state));
                let has = |kind: &FileKind| state.file(*kind).is_some();
                names.extend(FileKind::ALL.iter().copied().filter(has).map(|kind| {
                    let what = match kind {
                        FileKind::Pdf => "",
                        FileKind::Html => ", página web",
                        FileKind::Input => ", datos",
                        FileKind::Evidence => ", soportes",
                    };
                    let name = format!("{named}{what}.{}", kind.extension());
                    Keepsake::file(to(&format!("archivo/{}", address(kind))), name)
                }));
                names.push(Keepsake::page(to(""), named));
            }
        }
        for (card, entries) in lists(tx)? {
            let list = &card.list_id;
            names.push(Keepsake::page(lists::ui::href(list, ""), card.metadata.name.to_string()));
            names.extend(entries.iter().filter_map(|entry| {
                let name = entry.content.as_ref()?.primary_name.to_string();
                let place = lists::ui::href(list, &format!("entradas/{}", entry.entry_id));
                Some(Keepsake::page(place, name))
            }));
        }
        Ok(names)
    }

    fn lists(&self, _app: &App, tx: &Tx) -> Result<Vec<Listing>> {
        let people = tx.names()?;
        let mut reports = Vec::new();
        for (case, title) in shown(tx)? {
            reports.extend(issued::every(tx, &case)?.iter().map(|report| {
                let state = &report.state;
                vec![
                    title.clone(),
                    genre(state).into(),
                    report.revision.to_string(),
                    state.status.label().into(),
                    time::moment(state.created_at),
                    people.of(&state.requested_by).into(),
                ]
            }));
        }
        let mut entries = Vec::new();
        for (card, found) in lists(tx)? {
            entries.extend(found.iter().filter_map(|entry| row(&card, entry)));
        }
        Ok(vec![
            Listing { name: "informes", one: "informe", columns: REPORT, rows: reports },
            Listing {
                name: "entradas de listas",
                one: "entrada de lista",
                columns: ENTRY,
                rows: entries,
            },
        ])
    }

    fn erase(&self, app: &App, tx: &Tx) -> Result<u64> {
        let files = Files::new(&app.cfg.data);
        let reports: Vec<String> = tx.values(
            "SELECT report_id FROM reports_report_request WHERE tenant_id = ?",
            [tx.tenant()?],
        )?;
        reports.iter().map(|report| files.erase(report)).sum()
    }
}

/// Every list with the entries that can be read today.
fn lists(tx: &Tx) -> Result<Vec<(PrivateList, Vec<Entry>)>> {
    let mut found = Vec::new();
    let mut after = String::new();
    loop {
        let page = store::list(tx, &after, 100)?;
        for card in page.items {
            let open = !card.expired(tx.now().date()) && !store::is_purged(tx, &card.list_id)?;
            let version = if open { card.content_version } else { 0 };
            let (entries, _) = store::entries(tx, &card.list_id, version)?;
            found.push((card, entries));
        }
        match page.next_cursor {
            Some(next) => after = next,
            None => return Ok(found),
        }
    }
}

fn row(card: &PrivateList, entry: &Entry) -> Option<Vec<String>> {
    let content = entry.content.as_ref()?;
    let others: Vec<String> = content.aliases.iter().map(ToString::to_string).collect();
    Some(vec![
        card.metadata.name.to_string(),
        content.primary_name.to_string(),
        content.identifier.as_ref().map(|nit| nit.full()).unwrap_or_default(),
        content.category.to_string(),
        others.join(", "),
        content.valid_until.map(time::date).unwrap_or_default(),
        content.source_reference.to_string(),
        content.private_note.to_string(),
    ])
}
