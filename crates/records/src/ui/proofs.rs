//! Files that answer what the policy asks a person to check: one person offers a file and
//! another accepts it.

use serde::Deserialize;
use traza_cases::{
    Cases,
    policy::{PolicyCheck, Requirement},
    ui::Sheet,
    work::Revision,
};
use traza_db::Tx;
use traza_kit::{At, Identifier, Result, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Path, Response, Routes, html,
    ui::{self, Choice, Item, Mark},
};

use super::{back, href, requests, words};
use crate::{
    document::{DocumentView, Quarantine, Reason},
    proof::{self, Proof, ProofState, Propose, Settle},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .form("/cases/{case}/documentos/soportes", propose)
        .form("/cases/{case}/documentos/soportes/{proof}", settle)
        .form("/cases/{case}/documentos/soportes/{proof}/retiro", withdraw)
}

/// What the policy asks a person to answer with a file, and the files offered so far.
pub(super) struct Proofs(Vec<Asked>);

struct Asked {
    rule: PolicyCheck,
    /// Newest first. Only those that answer the rule as it reads today.
    offered: Vec<Proof>,
}

/// Whether a rule has an answer the policy accepts now.
enum Standing {
    Missing,
    Waiting,
    Valid(At),
    Over(At),
}

impl Proofs {
    pub fn of(tx: &Tx, work: &Revision) -> Result<Self> {
        let all = proof::of_case(tx, &work.case_id)?;
        let asked = proof::asked(work)?.into_iter().map(|rule| {
            let mut offered = Vec::new();
            for proof in all.iter().rev() {
                if proof.current(&rule)? {
                    offered.push(proof.clone());
                }
            }
            Ok(Asked { rule, offered })
        });
        asked.collect::<Result<_>>().map(Self)
    }
}

impl Asked {
    fn standing(&self, files: &[DocumentView], now: At) -> Standing {
        let with = |state| {
            let counts = move |proof: &&Proof| proof.state == state && counts(files, proof);
            self.offered.iter().filter(counts)
        };
        let until = with(ProofState::Accepted).map(|proof| proof.lasts_until(&self.rule));
        match until.max() {
            Some(until) if until > now => Standing::Valid(until),
            _ if with(ProofState::Proposed).next().is_some() => Standing::Waiting,
            Some(until) => Standing::Over(until),
            None => Standing::Missing,
        }
    }
}

fn file_of<'a>(files: &'a [DocumentView], proof: &Proof) -> Option<&'a DocumentView> {
    files.iter().find(|view| view.document.document_id == proof.document_id)
}

/// An answer is worth nothing while its file cannot be opened.
fn counts(files: &[DocumentView], proof: &Proof) -> bool {
    file_of(files, proof).is_some_and(|view| view.document.quarantine == Quarantine::Clean)
}

fn title<'a>(files: &'a [DocumentView], proof: &Proof) -> &'a str {
    file_of(files, proof).map_or("Documento eliminado", DocumentView::title)
}

/// `720` hours read as `30 días`.
fn span(hours: i64) -> String {
    if hours % 24 == 0 {
        fmt::count(hours / 24, "día", "días")
    } else {
        fmt::count(hours, "hora", "horas")
    }
}

pub(super) fn section(
    sheet: &Sheet,
    proofs: &Proofs,
    files: &[DocumentView],
    caller: &Caller,
) -> Html {
    if proofs.0.is_empty() {
        return html! {};
    }
    html! {
        section id="soportes" {
            h2 { "Soportes que pide la política" }
            p.muted { "Cada uno se responde con un archivo de este caso. Una persona lo propone y otra lo acepta." }
            div { @for asked in &proofs.0 { (one(sheet, asked, files, caller)) } }
        }
    }
}

fn one(sheet: &Sheet, asked: &Asked, files: &[DocumentView], caller: &Caller) -> Html {
    let rule = &asked.rule;
    let standing = asked.standing(files, At::now());
    let day = |at: At| time::date(at.local_date());
    let (mark, text) = match standing {
        Standing::Missing => (Mark::Open, "Falta un archivo".into()),
        Standing::Waiting => (Mark::Due, "Por revisar".into()),
        Standing::Valid(until) => (Mark::Full, format!("Aceptado, vale hasta el {}", day(until))),
        Standing::Over(until) => (Mark::Due, format!("Dejó de valer el {}", day(until))),
    };
    let answered = matches!(standing, Standing::Valid(_));
    let check = sheet.work.content.find_check(&rule.check_id);
    let concluded = check.is_some_and(|check| check.review.settled());
    html! {
        details.more open[!(answered && concluded)] {
            summary {
                span.stack.tight {
                    span {
                        (rule.label)
                        @if rule.requirement == Requirement::Required { " " span.muted { "(obligatorio)" } }
                    }
                    (ui::mark(mark, &text))
                }
            }
            div.stack {
                p.muted { (rule.rationale) " Un archivo aceptado vale " (span(rule.freshness_hours)) "." }
                @if !asked.offered.is_empty() { (offered(sheet, asked, files)) }
                @for proof in asked.offered.iter().filter(|proof| counts(files, proof)) {
                    (answer(sheet, proof, files, caller))
                }
                @if answered && !concluded {
                    p { "Falta registrar la conclusión en " a href=(sheet.href("verificaciones")) { "Verificaciones" } "." }
                }
                @if caller.can("case:write") && matches!(standing, Standing::Missing | Standing::Over(_)) {
                    (offer(sheet, rule, files, caller))
                }
            }
        }
    }
}

fn offered(sheet: &Sheet, asked: &Asked, files: &[DocumentView]) -> Html {
    ui::items(asked.offered.iter().map(|proof| {
        let case = &sheet.work.case_id;
        let who = sheet.names.of(&proof.updated_by);
        let what = match proof.state {
            ProofState::Proposed => "Lo propuso",
            ProofState::Accepted => "Lo aceptó",
            ProofState::Rejected => "Lo rechazó",
            ProofState::Withdrawn => "Lo retiró",
        };
        let state = match file_of(files, proof) {
            Some(view) if !counts(files, proof) => words::file(&view.document, false),
            _ => words::proof(proof.state),
        };
        let item = Item::new(href(case, &proof.document_id), title(files, proof))
            .meta(format!("{what} {who}, {}", time::moment(proof.updated_at)))
            .aside(state);
        if proof.rationale.is_empty() { item } else { item.body(&*proof.rationale) }
    }))
}

/// What the person looking can do with one offered file.
fn answer(sheet: &Sheet, proof: &Proof, files: &[DocumentView], caller: &Caller) -> Html {
    let path = href(&sheet.work.case_id, &format!("soportes/{}", proof.proof_id));
    let name = title(files, proof);
    let mine = *proof.proposed_by == *caller.viewer.principal;
    let reviews = caller.can("case:review");
    let why = ui::textarea("rationale", "Qué miraste").max(2000).hint("Al menos 10 caracteres.");
    let version = ui::hidden("version", proof.revision);
    match proof.state {
        ProofState::Proposed if mine => html! {
            div.row {
                p.muted { "Tú propusiste " (name) ". Otra persona tiene que aceptarlo." }
                @if caller.can("case:write") {
                    (ui::form(&format!("{path}/retiro"), html! {
                        (version)
                        button.btn.small type="submit" { "Retirar la propuesta" }
                    }))
                }
            }
        },
        ProofState::Proposed if reviews => ui::form(
            &path,
            html! {
                (version)
                (ui::radios("accepted", &format!("¿{name} demuestra lo que se pide?"),
                    &ui::choices([("true", "Sí, sirve"), ("false", "No sirve")]), ""))
                (why)
                (ui::submit("Guardar respuesta"))
            },
        ),
        ProofState::Accepted if reviews => ui::more(
            &format!("Dejar de aceptar {name}"),
            ui::form(
                &path,
                html! {
                    (version)
                    (ui::hidden("accepted", false))
                    p { "La política volverá a quedar sin este soporte." }
                    (why)
                    (ui::submit("Dejar de aceptarlo"))
                },
            ),
        ),
        _ => html! {},
    }
}

fn offer(sheet: &Sheet, rule: &PolicyCheck, files: &[DocumentView], caller: &Caller) -> Html {
    let case = &sheet.work.case_id;
    let clean = |view: &&DocumentView| view.document.quarantine == Quarantine::Clean;
    let usable: Vec<_> = files
        .iter()
        .filter(clean)
        .map(|view| Choice::new(&*view.document.document_id, view.title_among(files)))
        .collect();
    if usable.is_empty() {
        return html! {
            p { "Sube el archivo o pídeselo a la otra empresa. Cuando esté aquí, podrás proponerlo." }
            div.row {
                (ui::btn("#subir", "Subir archivos"))
                @if requests::allowed(caller) { (ui::btn(&href(case, "solicitudes/nueva"), "Pedir documentos")) }
            }
        };
    }
    ui::form(
        &href(case, "soportes"),
        html! {
            (ui::hidden("check_id", &rule.check_id))
            (ui::select("document_id", "Archivo que lo demuestra", usable))
            (ui::textarea("note", "Dónde mirar").max(2000).optional().placeholder("El certificado está en la página 2"))
            (ui::submit("Proponer archivo"))
        },
    )
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Offer {
    check_id: Identifier,
    document_id: Identifier,
    #[serde(default)]
    note: Str<0, 2000>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Answer {
    version: i64,
    accepted: bool,
    rationale: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Withdrawal {
    version: i64,
}
unchecked!(Offer, Answer, Withdrawal);

async fn propose(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Offer>,
) -> Out<Response> {
    let body = Propose { check_id: form.check_id, document_id: form.document_id, note: form.note };
    caller.write(|tx| {
        super::document::find(tx, &case, &body.document_id)?;
        proof::propose(tx, caller.get::<Cases>(), &case, &body, &key)
    })?;
    Ok(back(&case, "#soportes", "Archivo propuesto. Falta que otra persona lo acepte."))
}

async fn settle(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Answer>,
) -> Out<Response> {
    let body = Settle {
        expected_revision: form.version,
        accepted: form.accepted,
        rationale: form.rationale,
    };
    caller.write(|tx| proof::settle(tx, &case, &id, &body, &key))?;
    let message = if body.accepted { "Soporte aceptado" } else { "Soporte rechazado" };
    Ok(back(&case, "#soportes", message))
}

async fn withdraw(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Withdrawal>,
) -> Out<Response> {
    caller.write(|tx| proof::withdraw(tx, &case, &id, form.version, &key))?;
    Ok(back(&case, "#soportes", "Propuesta retirada"))
}
