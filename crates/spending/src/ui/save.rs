//! Keeps in a case what a body has spent until today.

use serde::Deserialize;
use traza_access::plan::{self, Product};
use traza_cases::{
    folder::{self, AddNote, Proof, ProofKind},
    ui::{back, offered},
};
use traza_db::Key;
use traza_kit::{Error, Identifier, Result, Str, fmt, unchecked};
use traza_market::{parts::explained, portal};
use traza_net::Evidence;
use traza_web::{
    Caller, Form, Html, Out, Path, Response, html,
    ui::{self, hidden},
};

use super::{
    body::{Subject, detail, history, lead},
    percent,
};
use crate::{
    history::{FUNCTIONS, Report},
    money::Budget,
};

/// Sectors and sources that a note tells.
const TOLD: usize = 6;

pub(super) fn order(caller: &Caller, subject: &Subject, report: &Report) -> Result<Html> {
    let cases = if caller.can("case:write") { offered(caller)? } else { Vec::new() };
    let named: Vec<_> = cases.into_iter().map(|one| (one.case_id, one.name)).collect();
    if named.is_empty() {
        return Ok(html! {});
    }
    let action = format!("{}/caso", subject.href());
    Ok(html! {
        (ui::button_dialog("guardar", "Guardar en un caso", ""))
        (ui::dialog("guardar", "Guardar en un caso", ui::form(&action, html! {
            (hidden("anio", report.cut.year))
            (hidden("corte", report.cut.month))
            (ui::select("caso", "Caso", ui::choices(named))
                .hint("Queda como una nota con las cifras de este reporte."))
            (ui::submit("Guardar"))
        })))
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Kept {
    caso: Identifier,
    anio: i32,
    corte: u32,
}
unchecked!(Kept);

pub(super) async fn of_place(
    caller: Caller,
    Path(code): Path<String>,
    Form(key, form): Form<Kept>,
) -> Out<Response> {
    keep(&caller, &Subject::place(&code)?, &key, &form).await.map_err(Into::into)
}

pub(super) async fn of_body(
    caller: Caller,
    Path(number): Path<String>,
    Form(key, form): Form<Kept>,
) -> Out<Response> {
    let subject = Subject::body(&caller, &number).await.map_err(explained)?;
    keep(&caller, &subject, &key, &form).await.map_err(Into::into)
}

async fn keep(caller: &Caller, subject: &Subject, key: &Key, form: &Kept) -> Result<Response> {
    caller.require("geography:read")?;
    caller.read(|tx| plan::product(tx, Product::Place))?;
    let history = history(caller, subject).await.map_err(explained)?;
    let report = history.choose(Some(form.anio), Some(form.corte)).ok_or_else(|| {
        Error::missing("SPENDING_NOT_FOUND", "La Contraloría ya no publica ese reporte.")
    })?;
    let detail = detail(caller, subject, report).await.ok();
    let name = subject.name(Some(&history));
    let mut lines = vec![
        format!("En qué gasta {name}, {}", report.cut.title()),
        lead(report),
        String::new(),
        "Para qué".into(),
    ];
    let line = |name: &str, amounts: &crate::money::Amounts| {
        let done = amounts.done().map(|done| format!(", pagado el {}", percent(done)));
        format!("{name}: {}{}", fmt::cop_short(amounts.committed), done.unwrap_or_default())
    };
    for (account, name, _) in FUNCTIONS {
        let amounts = report.function(account);
        if !amounts.is_zero() {
            lines.push(line(name, &amounts));
        }
    }
    if let Some(detail) = detail.as_ref().filter(|detail| detail.adds_up()) {
        for (title, shares) in [
            ("Inversión por sector", detail.sectors()),
            ("De dónde sale el dinero", detail.sources()),
        ] {
            if !shares.is_empty() {
                lines.extend([String::new(), title.to_owned()]);
                lines.extend(shares.iter().take(TOLD).map(|one| line(&one.name, &one.amounts)));
            }
        }
    }
    let before = report.total(Budget::Before);
    if !before.is_zero() {
        lines.extend([String::new(), line("Compromisos de años anteriores", &before)]);
    }
    let read = std::iter::once(&history.evidence).chain(detail.iter().map(|read| &read.evidence));
    let evidence = read.map(|read| proof(subject, report, read)).collect::<Result<Vec<_>>>()?;
    let note = AddNote { body: Str::clip(lines.join("\n")), evidence };
    let case = caller.write(|tx| folder::add_note(tx, &form.caso, &note, key, Some("spending")))?;
    Ok(back(&case.case_id, "", "Las cuentas quedaron como una nota"))
}

fn proof(subject: &Subject, report: &Report, read: &Evidence) -> Result<Proof> {
    let text = |text: String| Str::new(text).map_err(Error::internal);
    let sha = &read.sha256;
    Ok(Proof {
        evidence_id: text(format!(
            "{}:{}:{}",
            read.dataset,
            subject.code,
            &sha[..12.min(sha.len())]
        ))?,
        evidence_type: ProofKind::Query,
        object_id: format!("{} {}", subject.code, report.written),
        source_revision_id: Some(text(sha.clone())?),
        label: portal::name(&read.dataset).to_owned(),
        access_class: "PUBLIC".into(),
        as_of: Some(read.fetched_at),
        uri: Some(portal::page(&read.dataset)),
    })
}
