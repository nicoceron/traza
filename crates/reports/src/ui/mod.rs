//! Pages of the reports of a case.

mod changes;
mod compare;
mod cover;
pub(crate) mod read;
mod retention;
mod said;
mod share;
mod shared;
mod tab;

use traza_cases::{Cases, ui as cases};
use traza_db::Names;
use traza_kit::{Result, text::slug};
use traza_web::{Caller, Page, Routes, ui::Section};

use crate::{
    issued::{self, FileKind, Input, State},
    paper::{self, Frame, Paper, html},
};

pub fn routes() -> Routes {
    Routes::new()
        .merge(tab::routes())
        .merge(read::routes())
        .merge(compare::routes())
        .merge(cover::routes())
        .merge(share::routes())
        .merge(shared::routes())
        .merge(retention::routes())
        .keeps(&[
            "/cases/{case}/informes",
            "/cases/{case}/informes/{report}",
            "/cases/{case}/informes/{report}/archivo/{kind}",
        ])
}

/// Address of one report of a case, or of something about it.
pub(crate) fn place(case: &str, report: &str, part: &str) -> String {
    let slash = if part.is_empty() { "" } else { "/" };
    cases::href(case, &format!("informes/{report}{slash}{part}"))
}

/// A page about one report, under the case it belongs to.
fn page(title: &str, case: &str, name: &str) -> Page {
    Page::new(title, Section::Cases)
        .style(html::STYLE)
        .crumb("/cases", "Casos")
        .crumb(cases::href(case, ""), name)
        .crumb(cases::href(case, "informes"), "Informes")
}

/// Sets a report that was not issued by this version, or was not issued at all.
fn paper(
    caller: &Caller,
    input: &Input,
    names: &Names,
    workspace: &str,
    issued: Option<(traza_kit::At, &str)>,
) -> Result<Paper> {
    paper::compose(input, &Frame { cases: caller.get::<Cases>(), names, workspace, issued })
}

/// Name of a downloaded file. The one of a covered copy says nothing about the case.
pub(crate) fn file_name(covered: bool, title: &str, revision: i64, kind: FileKind) -> String {
    let name = if covered {
        "extracto-de-informe".into()
    } else {
        let title: String = slug(title).replace('_', "-").chars().take(60).collect();
        format!("informe-{}", title.trim_matches('-'))
    };
    let part = match kind {
        FileKind::Html | FileKind::Pdf => "",
        FileKind::Input => "-datos",
        FileKind::Evidence => "-soportes",
    };
    format!("{name}-v{revision}{part}.{}", kind.extension())
}

/// What a report is called in a list.
pub(crate) fn genre(state: &State) -> &'static str {
    if state.template_code == issued::COVERED { "Copia con partes cubiertas" } else { "Informe" }
}
