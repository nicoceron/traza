//! One comparison: what it concluded, who took part, and how to decide it or do it again.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, on_paper, options, redirect_with,
    ui::{self, Item, Section, Tone},
};

use super::{
    TITLE, address, gone,
    sides::{FIELDS, Side, side_by_side, signs},
    standing,
};
use crate::{
    Cases,
    drafts::forms::{Place, Unfinished},
    identity::{
        Mapping, MappingView, Observation, Pointer, Reason, ReplaceObservations, ReviewMapping,
        Status, Verdict,
    },
    ui::{href, words},
    work::{Evidence, Revision},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/identity/{mapping}", one)
        .form("/identity/{mapping}/decision", decide)
        .form("/identity/{mapping}/evidencia", replace)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    revision: i64,
    decision: Verdict,
    rationale: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Replacement {
    revision: i64,
    case_revision: i64,
    con_revision: i64,
    purpose: Reason,
    rationale: Reason,
}
unchecked!(Decision, Replacement);

/// Everything the page of one comparison says.
struct Record {
    view: MappingView,
    history: Vec<Mapping>,
    conflicts: Vec<MappingView>,
    subject: Revision,
    source: Revision,
    names: Names,
    left: Unfinished,
}

async fn one(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let record = caller.read(|tx| {
        let view = cases.mapping_view(tx, &id, None)?;
        Ok(Record {
            history: cases.mapping_history(tx, &id, None, 20)?.items,
            conflicts: cases.mapping_conflicts(tx, &id, "", 20)?.items,
            subject: cases.get(tx, &view.record.subject.pointer.case_id, None)?,
            source: cases.get(tx, &view.record.source.pointer.case_id, None)?,
            names: tx.names()?,
            left: Unfinished::of(tx, Place::Case(view.record.subject.pointer.case_id.clone()))?,
            view,
        })
    })?;
    let mapping = &record.view.record;
    // A comparison that no longer counts is judged again by what the cases hold today.
    let (a, b, caption) = match record.now() {
        [Some(a), Some(b)] if !record.view.current() => {
            (a, b, "Los dos registros como están ahora")
        }
        _ => (&mapping.subject.evidence, &mapping.source.evidence, "Los dos registros"),
    };
    let sides = [
        Side {
            label: "Este caso",
            case: &record.subject.case_id,
            title: &record.subject.title,
            item: a,
        },
        Side {
            label: "El otro registro",
            case: &record.source.case_id,
            title: &record.source.title,
            item: b,
        },
    ];
    Ok(Page::new(format!("¿{} y {} son la misma empresa?", a.title(), b.title()), Section::Cases)
        .crumb("/cases", "Casos")
        .crumb("/identity", TITLE)
        .lead(conclusion(&record))
        .body(html! {
            div.split {
                div.stack {
                    @if !record.view.current() { (what_changed(&record)) }
                    (side_by_side(caption, &sides))
                    (signs(a, b))
                    @if record.view.current() { (review(&caller, &record)) } @else { (renewal(&caller, &record)) }
                }
                aside.stack {
                    (steps(&record))
                    @if !record.conflicts.is_empty() {
                        section {
                            h2 { "El otro registro también se comparó con" }
                            (ui::items(record.conflicts.iter().map(|view| {
                                Item::new(address(&view.record.mapping_id), view.record.subject.evidence.title())
                                    .meta(standing(view))
                            })))
                        }
                    }
                }
            }
        }))
}

impl Record {
    fn form(&self, path: &str, what: &str, body: Html) -> Html {
        let mapping = &self.view.record;
        let action = format!("{}/{path}", address(&mapping.mapping_id));
        let [a, b] = [&mapping.subject, &mapping.source].map(|side| side.evidence.title());
        let name = action.trim_start_matches('/');
        self.left.form(&action, name, &format!("{what} {a} y {b}"), Some(mapping.revision), body)
    }

    /// What each case holds today about its company. `None` when it no longer keeps it.
    fn now(&self) -> [Option<&Evidence>; 2] {
        let mapping = &self.view.record;
        [(&mapping.subject, &self.subject), (&mapping.source, &self.source)].map(|(seen, work)| {
            let identity = &seen.evidence.source_identity;
            work.evidence.iter().find(|item| item.source_identity == *identity)
        })
    }
}

/// One sentence with the conclusion that counts today.
fn conclusion(record: &Record) -> String {
    let mapping = &record.view.record;
    let who = record.names.of(&mapping.updated_by);
    let day = time::date(mapping.updated_at.local_date());
    if !record.view.current() {
        return "Uno de los registros cambió en su caso después de compararlos. Lo que se decidió ya no cuenta.".into();
    }
    match mapping.status {
        Status::Unresolved => "Nadie lo ha decidido todavía.".into(),
        Status::Accepted => format!("{who} decidió el {day} que son la misma empresa."),
        Status::Rejected => format!("{who} decidió el {day} que son empresas distintas."),
        Status::Disputed => format!("{who} dijo el {day} que no está claro."),
    }
}

fn review(caller: &Caller, record: &Record) -> Html {
    let mapping = &record.view.record;
    let whole = mapping.subject.evidence.complete && mapping.source.evidence.complete;
    let offered = options!(Verdict)
        .into_iter()
        .filter(|choice| whole || choice.value != Verdict::Accepted.as_str())
        .collect::<Vec<_>>();
    let title = if mapping.status == Status::Unresolved { "Decide" } else { "Cambia la decisión" };
    let purpose = ui::facts_lines([("Para qué se comparan", html! { (mapping.purpose) })]);
    if on_paper() {
        return purpose;
    }
    html! {
        section.narrow {
            h2 { (title) }
            (purpose)
            @if !caller.can("identity:review") {
                p.muted { "La decide alguien que pueda revisar identidades en tu espacio." }
            } @else {
                @if !whole {
                    (ui::note(Tone::Warn, "Una lectura quedó incompleta", html! { "Con lo que hay no se puede confirmar que sean la misma empresa." }))
                }
                (record.form("decision", "La decisión sobre", html! {
                    (ui::hidden("revision", mapping.revision))
                    (ui::radios("decision", "Qué concluyes", &offered, ""))
                    (ui::textarea("rationale", "En qué te basas").min(3).max(2000)
                        .placeholder("El certificado de existencia muestra el cambio de nombre"))
                    (ui::submit("Guardar la decisión"))
                }))
            }
        }
    }
}

fn what_changed(record: &Record) -> Html {
    let mapping = &record.view.record;
    let pairs =
        [(&mapping.subject.evidence, &record.subject), (&mapping.source.evidence, &record.source)];
    html! {
        section {
            h2 { "Lo que cambió" }
            @for ((seen, work), now) in pairs.into_iter().zip(record.now()) {
                @match now {
                    None => p { "El registro de " (seen.title()) " ya no está en " a href=(href(&work.case_id, "evidencia")) { (work.title) } "." },
                    Some(now) if now != seen => (moved(seen, now)),
                    Some(_) => {}
                }
            }
        }
    }
}

/// A way to compare again, when both cases still keep a record of the same companies.
fn renewal(caller: &Caller, record: &Record) -> Html {
    let mapping = &record.view.record;
    let possible = record.now().iter().all(Option::is_some) && caller.can("case:write");
    html! {
        @if possible {
            section.narrow {
                h2 { "Compáralos con lo que hay ahora" }
                (record.form("evidencia", "La nueva comparación de", html! {
                    (ui::hidden("revision", mapping.revision))
                    (ui::hidden("case_revision", record.subject.revision))
                    (ui::hidden("con_revision", record.source.revision))
                    (ui::text("purpose", "Para qué necesitas saberlo").min(3).max(2000).value(&mapping.purpose))
                    (ui::textarea("rationale", "Qué ves en los registros de ahora").min(3).max(2000))
                    (ui::submit("Comparar de nuevo"))
                    p.muted { "Alguien tendrá que decidir otra vez. Lo anterior queda en el historial." }
                }))
            }
        }
    }
}

/// The fields people recognise that are different in the newer reading.
fn moved(seen: &Evidence, now: &Evidence) -> Html {
    let mut lines = Vec::new();
    if seen.title() != now.title() {
        lines.push(("Nombre", seen.title(), now.title()));
    }
    let say = |value: Option<String>| value.unwrap_or_else(|| "sin dato".into());
    let mut line = |label, before: Option<String>, after: Option<String>| {
        if before != after {
            lines.push((label, say(before), say(after)));
        }
    };
    line("NIT", words::nit(seen), words::nit(now));
    for (field, label) in FIELDS {
        line(label, seen.text(field).map(str::to_owned), now.text(field).map(str::to_owned));
    }
    html! {
        p { "El directorio publicó otra cosa sobre " strong { (seen.title()) } "." }
        @if lines.is_empty() {
            p.muted { "Cambió la versión de la fuente, no los datos que se comparan aquí." }
        } @else {
            ul { @for (label, before, after) in lines { li { (label) ", antes " (before) " y ahora " (after) } } }
        }
    }
}

fn steps(record: &Record) -> Html {
    let entries: Vec<_> = record
        .history
        .iter()
        .map(|step| {
            let who = record.names.of(&step.updated_by);
            let what = match step.status {
                Status::Unresolved if step.revision == 1 => "los comparó",
                Status::Unresolved => "los comparó de nuevo",
                Status::Accepted => "decidió que son la misma empresa",
                Status::Rejected => "decidió que son empresas distintas",
                Status::Disputed => "dijo que no está claro",
            };
            (step.updated_at, html! { (who) " " (what) }, Some(html! { (step.rationale) }))
        })
        .collect();
    let decided = record.history.first().filter(|last| last.status != Status::Unresolved);
    let proposed = record.history.iter().find(|step| step.status == Status::Unresolved);
    let alone =
        decided.zip(proposed).is_some_and(|(last, first)| last.updated_by == first.updated_by);
    html! {
        section {
            h2 { "Quién hizo qué" }
            (ui::history(&entries))
            @if alone { p.muted { "La misma persona los comparó y lo decidió." } }
        }
    }
}

/// The top of the page, which says what is concluded now.
fn concluded(id: &str) -> String {
    format!("{}#contenido", address(id))
}

async fn decide(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Decision>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        let seen = cases.mapping(tx, &id, Some(form.revision))?;
        let body = ReviewMapping {
            expected_revision: seen.revision,
            expected_sha256: seen.sha256,
            decision: form.decision,
            rationale: form.rationale,
        };
        cases.review_mapping(tx, &id, &body, &key)
    })?;
    Ok(redirect_with(concluded(&id), "Decisión guardada"))
}

async fn replace(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Replacement>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    caller.write(|tx| {
        let seen = cases.mapping(tx, &id, Some(form.revision))?;
        let side = |old: &Observation, revision: i64| {
            let work = cases.get(tx, &old.pointer.case_id, Some(revision))?;
            let same = |item: &&Evidence| item.source_identity == old.evidence.source_identity;
            work.evidence.iter().find(same).map(|item| Pointer::to(&work, item)).ok_or_else(gone)
        };
        let body = ReplaceObservations {
            subject: side(&seen.subject, form.case_revision)?,
            source: side(&seen.source, form.con_revision)?,
            purpose: form.purpose,
            rationale: form.rationale,
            expected_revision: seen.revision,
            expected_sha256: seen.sha256,
        };
        cases.replace_observations(tx, &id, &body, &key)
    })?;
    Ok(redirect_with(concluded(&id), "Comparación guardada"))
}
