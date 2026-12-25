//! One value read from a document: what it says, where, and what others think of it.

use serde::Deserialize;
use traza_cases::{Cases, citation::ExtractionReview, ui::Sheet};
use traza_db::{Names, Tx};
use traza_kit::{Error, List, Result, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options,
    ui::{self, Choice, Tone, cell},
};

use super::{back, document::find, href, inside, note::Noted, reading, words};
use crate::{
    chain::Chained,
    document::{self, DocumentView, Quarantine, Reason, page_key},
    extraction::{self, Correct, Extraction, ExtractionView},
    judgement::{Corroboration, Judgement},
    link::{self, Link, LinkKind},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/documentos/valores", list)
        .page("/cases/{case}/documentos/valores/{value}", one)
        .form("/cases/{case}/documentos/valores/{value}", review)
        .form("/cases/{case}/documentos/valores/{value}/correccion", correct)
}

/// Rows of noted values with the place each one was read from.
pub(super) fn table(
    case: &str,
    values: &[&ExtractionView],
    files: &[DocumentView],
    names: &Names,
) -> Html {
    let rows = values.iter().map(|view| {
        let item = &view.extraction;
        let source = files.iter().find(|file| file.document.document_id == item.document_id);
        let id = &item.extraction_id;
        vec![
            cell(html! {
                a href=(href(case, &format!("valores/{id}"))) { (view.value.as_deref().unwrap_or("Dato eliminado")) }
                small { (item.label) }
            }),
            cell(html! {
                a href=(place(case, item)) { "Página " (item.locator.page_number) }
                @if let Some(source) = source { small { (source.title()) } }
            }),
            cell(html! {
                (words::noted(view))
                @if item.corroboration != Corroboration::None { small { (words::corroboration(item.corroboration)) } }
            }),
            cell(html! { (names.of(&item.recorded_by)) small { (time::moment(item.updated_at)) } }),
        ]
    });
    html! { (ui::table(["Dato", "Dónde está", "Revisión", "Lo anotó"]).label("Datos anotados").rows(rows)) }
}

/// The page of the document where a value was read, at the exact sentence.
fn place(case: &str, item: &Extraction) -> String {
    let page = item.locator.page_number;
    href(case, &format!("{}?pagina={page}#dato-{}", item.document_id, item.extraction_id))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filter {
    revision: Option<ExtractionReview>,
}
unchecked!(Filter);

async fn list(caller: Caller, Path(case): Path<String>, Query(q): Query<Filter>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let (sheet, mut values, files) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, cases)?;
        Ok((sheet, extraction::of_case(tx, &case)?, document::of_case(tx, &case)?))
    })?;
    // What went away with its document needs nobody, so it closes the list.
    values.sort_by_key(ExtractionView::erased);
    let stands = |view: &ExtractionView, review: ExtractionReview| {
        !view.erased() && view.extraction.review == review
    };
    let count =
        |review: ExtractionReview| values.iter().filter(|view| stands(view, review)).count();
    let label = |text: &str, count: usize| format!("{text} ({count})");
    let chips = [
        (None, label("Todos", values.len())),
        (
            Some(ExtractionReview::Unreviewed.as_str()),
            label("Por revisar", count(ExtractionReview::Unreviewed)),
        ),
        (
            Some(ExtractionReview::Accepted.as_str()),
            label("Revisados", count(ExtractionReview::Accepted)),
        ),
        (
            Some(ExtractionReview::Rejected.as_str()),
            label("Rechazados", count(ExtractionReview::Rejected)),
        ),
        (
            Some(ExtractionReview::NeedsInformation.as_str()),
            label("Falta información", count(ExtractionReview::NeedsInformation)),
        ),
    ];
    let shown: Vec<_> =
        values.iter().filter(|view| q.revision.is_none_or(|review| stands(view, review))).collect();
    let page = inside(&sheet, "Datos anotados")
        .lead("Lo que el equipo leyó en los documentos de este caso, con el lugar exacto.");
    Ok(page.body(html! {
        @if values.is_empty() {
            (ui::empty("Todavía no hay datos anotados", "Abre un archivo y selecciona la frase que importa.",
                ui::btn(&href(&case, ""), "Ver los archivos")))
        } @else {
            (ui::chips("revision", q.revision.map(ExtractionReview::as_str), &chips))
            @if shown.is_empty() {
                p.muted { "Ningún dato está en ese estado." }
            } @else {
                (table(&case, &shown, &files, &sheet.names))
            }
        }
    }))
}

/// Everything the page of one value shows.
struct Opened {
    sheet: Sheet,
    view: ExtractionView,
    source: DocumentView,
    /// The page it was read from, when the document has text.
    page: Option<String>,
    history: Vec<ExtractionView>,
    choices: Vec<(Link, String)>,
}

fn open(tx: &Tx, cases: &Cases, case: &str, id: &str) -> Result<Opened> {
    let sheet = Sheet::open(tx, case, cases)?;
    let view = extraction::get(tx, id, None)?;
    if *view.extraction.case_id != *case {
        return Err(Extraction::missing());
    }
    let (source, _) = find(tx, case, &view.extraction.document_id)?;
    let page = page_key(view.extraction.locator.page_number);
    Ok(Opened {
        page: document::content(tx, &view.extraction.document_id, "page", &page)?,
        history: extraction::history(tx, id, None, 50)?.items,
        choices: link::choices(tx, cases, case, Some(id))?,
        sheet,
        view,
        source,
    })
}

async fn one(caller: Caller, Path((case, id)): Path<(String, String)>) -> Out<Page> {
    let cases = caller.get::<Cases>();
    let opened = caller.read(|tx| open(tx, cases, &case, &id))?;
    let item = &opened.view.extraction;
    let title = opened.view.value.as_deref().unwrap_or("Dato eliminado");
    let usable = opened.source.document.quarantine == Quarantine::Clean;
    let lead = html! {
        (item.label) ", en la página " (item.locator.page_number) " de "
        a href=(place(&case, item)) { (opened.source.title()) }
    };
    let page = inside(&opened.sheet, title)
        .crumb(href(&case, &item.document_id), opened.source.title())
        .lead(lead);
    Ok(page.body(html! {
        div.split {
            div.stack {
                (sentence(&opened))
                (standing(&opened))
                @if usable && caller.can("case:review") { (reviewer(&opened, &caller)) }
            }
            aside.stack {
                (details(&opened))
                @if usable && caller.can("case:write") {
                    div.row {
                        (ui::btn(
                            &href(&case, &format!("{}?pagina={}&corregir={id}", item.document_id, item.locator.page_number)),
                            "Corregir este dato",
                        ))
                    }
                }
                @if opened.history.len() > 1 { (past(&opened)) }
            }
        }
    }))
}

fn sentence(opened: &Opened) -> Html {
    let Some(quote) = &opened.view.quote else {
        return ui::notice(
            Tone::Info,
            "El documento se eliminó",
            "Con él se borraron la frase y el valor. Queda el registro de quién lo anotó y qué se hizo con él.",
        );
    };
    let place = &opened.view.extraction.locator;
    let media = opened.source.document.media_type;
    html! {
        section {
            h2 { "Lo que dice el documento" }
            blockquote.words {
                @match (&opened.page, place.start, place.end) {
                    (Some(page), Some(start), Some(end)) => (reading::surroundings(page, start..end, media)),
                    _ => (quote),
                }
            }
        }
    }
}

fn standing(opened: &Opened) -> Html {
    let item = &opened.view.extraction;
    let names = &opened.sheet.names;
    if opened.view.erased() && item.review == ExtractionReview::Unreviewed {
        return html! { p { "Se eliminó antes de que otra persona lo revisara." } };
    }
    html! {
        section {
            h2 { "Revisión" }
            div.row { (words::review(item.review)) (words::corroboration(item.corroboration)) }
            @if item.review == ExtractionReview::Unreviewed {
                p.muted { "Nadie más ha comprobado que el documento diga esto." }
                // A value nobody reviewed only has a reason when someone corrected it.
                @if !item.rationale.is_empty() {
                    p { (names.of(&item.updated_by)) " lo corrigió el " (time::moment(item.updated_at)) ". " (item.rationale) }
                }
            } @else {
                p { (item.rationale) }
                p.muted { (names.of(&item.updated_by)) ", " (time::moment(item.updated_at)) }
            }
            @if !item.links.is_empty() {
                h3 { "Evidencia que se comparó" }
                (supports(&item.links, &opened.choices))
            }
        }
    }
}

/// The evidence behind a judgement, by the names it has today.
pub(super) fn supports(links: &[Link], choices: &[(Link, String)]) -> Html {
    html! {
        ul { @for link in links {
            li {
                @match choices.iter().find(|(known, _)| known == link) {
                    Some((_, name)) => (name),
                    None => { (link.kind.label()) ", cambió o se eliminó después de esta revisión" },
                }
            }
        } }
    }
}

/// The questions of a judgement, the same for a value and for a declaration of owners.
pub(super) fn judgement(
    question: &str,
    choices: &[(Link, String)],
    current: (ExtractionReview, Corroboration, &[Link]),
    mine: bool,
) -> Html {
    let reviews: Vec<_> = [
        (ExtractionReview::Accepted, "Sí, está bien"),
        (ExtractionReview::Rejected, "No, está mal"),
        (ExtractionReview::NeedsInformation, "Falta información para saberlo"),
    ]
    .into_iter()
    .filter(|(review, _)| !mine || *review != ExtractionReview::Accepted)
    .map(|(review, label)| Choice::new(review.as_str(), label))
    .collect();
    let compared: Vec<_> = options!(Corroboration)
        .into_iter()
        .filter(|choice| !mine || choice.value != Corroboration::Agrees.as_str())
        .collect();
    let evidence: Vec<_> =
        choices.iter().map(|(link, name)| Choice::new(link.token(), name)).collect();
    let chosen: Vec<_> = current.2.iter().map(Link::token).collect();
    let chosen: Vec<_> = chosen.iter().map(String::as_str).collect();
    let compared_with =
        [Corroboration::Agrees, Corroboration::Contradicts].map(Corroboration::as_str);
    html! {
        (ui::radios("review", question, &reviews, current.0.as_str()))
        (ui::radios("corroboration", "Comparado con otra evidencia del caso", &compared, current.1.as_str()))
        (ui::when("corroboration", &compared_with, html! {
            @if evidence.is_empty() {
                p.muted { "Este caso todavía no tiene otra evidencia para comparar." }
            } @else {
                (ui::multi("links[]", "Evidencia con que lo comparaste", &evidence, &chosen))
            }
        }))
        (ui::textarea("rationale", "Qué miraste").max(2000).hint("Al menos 10 caracteres."))
    }
}

/// What the page says around the form of a judgement.
pub(super) struct Judging {
    pub title: &'static str,
    /// For whoever noted it, before and after someone found something wrong.
    pub waiting: &'static str,
    pub wrong: &'static str,
    pub refuse: &'static str,
}

impl Judging {
    /// Whoever noted something may only say what is wrong with it. What was already reviewed is
    /// not asked again unless someone opens it.
    pub fn draw(&self, mine: bool, review: ExtractionReview, form: Html) -> Html {
        html! {
            section {
                @match (mine, review) {
                    (false, ExtractionReview::Unreviewed) => { h2 { (self.title) } (form) }
                    (false, _) => (ui::more("Cambiar la revisión", form)),
                    (true, ExtractionReview::Unreviewed) => {
                        p { (self.waiting) }
                        (ui::more(self.refuse, form))
                    }
                    (true, ExtractionReview::Accepted) => (ui::more(self.refuse, form)),
                    (true, _) => p { (self.wrong) },
                }
            }
        }
    }
}

fn reviewer(opened: &Opened, caller: &Caller) -> Html {
    let item = &opened.view.extraction;
    let mine = *item.recorded_by == *caller.viewer.principal;
    let current = (item.review, item.corroboration, &*item.links);
    let path = href(&opened.sheet.work.case_id, &format!("valores/{}", item.extraction_id));
    // The document that says it cannot also be what confirms it.
    let itself =
        |link: &Link| link.kind == LinkKind::Document && link.reference_id == item.document_id;
    let mut choices = opened.choices.clone();
    choices.retain(|(link, _)| !itself(link));
    let form = ui::form(
        &path,
        html! {
            (ui::hidden("expected", item.revision))
            (judgement("¿El documento dice eso?", &choices, current, mine))
            (ui::submit("Guardar revisión"))
        },
    );
    let texts = Judging {
        title: "Revisar este dato",
        waiting: "Tú lo anotaste, así que otra persona tiene que confirmarlo.",
        wrong: "Tú lo anotaste. Corrígelo, o pide que otra persona lo vuelva a mirar.",
        refuse: "Rechazarlo o decir que falta información",
    };
    texts.draw(mine, item.review, form)
}

fn details(opened: &Opened) -> Html {
    let item = &opened.view.extraction;
    let names = &opened.sheet.names;
    html! {
        section {
            h2 { "Procedencia" }
            (ui::facts([
                ("De dónde salió", html! { (item.provenance.label()) }),
                ("Cómo se tomó", html! { (item.processing.label()) }),
                ("Tipo de dato", html! { (item.value_kind.label()) }),
                ("Lo anotó", html! { (names.of(&item.recorded_by)) }),
            ]))
            p.muted { "Que alguien lo revise no lo convierte en un registro oficial." }
        }
    }
}

fn past(opened: &Opened) -> Html {
    let names = &opened.sheet.names;
    let entries: Vec<_> = opened
        .history
        .iter()
        .enumerate()
        .map(|(index, view)| {
            let item = &view.extraction;
            let who = names.of(&item.updated_by);
            let prior = opened.history.get(index + 1).map(|prior| &prior.extraction);
            let what = match prior {
                None => html! { (who) " lo anotó" },
                Some(prior)
                    if prior.value_sha256 != item.value_sha256
                        || prior.locator != item.locator
                        || prior.label != item.label
                        || prior.value_kind != item.value_kind =>
                {
                    html! { (who) " lo corrigió" }
                }
                Some(_) => html! { (who) " " (words::decided(item.review, "lo")) },
            };
            let detail = html! {
                @if let Some(value) = &view.value { div { (value) } }
                @if !item.rationale.is_empty() { div { (item.rationale) } }
            };
            (item.updated_at, what, Some(detail))
        })
        .collect();
    html! { section { h2 { "Historial" } (ui::history(&entries)) } }
}

/// What the form of a judgement sends.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Judged {
    expected: i64,
    review: ExtractionReview,
    corroboration: Corroboration,
    #[serde(default, rename = "links[]")]
    links: Vec<String>,
    rationale: Reason,
}
unchecked!(Judged);

impl Judged {
    pub fn judgement(self) -> Result<Judgement> {
        let missing =
            || Error::validation(Some("corroboration".into()), "CORROBORATION_EVIDENCE_REQUIRED");
        // Evidence chosen before deciding not to compare says nothing.
        let compared = self.corroboration != Corroboration::None;
        let links = self.links.iter().filter(|_| compared).map(|token| Link::parse(token));
        let links: Vec<_> = links.collect::<Option<_>>().ok_or_else(missing)?;
        if compared && links.is_empty() {
            return Err(missing());
        }
        let too_many = |code| Error::validation(Some("corroboration".into()), code);
        Ok(Judgement {
            expected_revision: self.expected,
            review: self.review,
            corroboration: self.corroboration,
            links: List::new(links).map_err(too_many)?,
            rationale: self.rationale,
        })
    }
}

async fn review(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Judged>,
) -> Out<Response> {
    let cases = caller.get::<Cases>();
    let body = form.judgement()?;
    caller.write(|tx| extraction::review(tx, cases, &id, &body, &key))?;
    Ok(back(&case, &format!("valores/{id}"), "Revisión guardada"))
}

async fn correct(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Noted>,
) -> Out<Response> {
    let required = |field: &str| Error::validation(Some(field.into()), "FIELD_REQUIRED");
    let reason = form.reason.clone().ok_or_else(|| required("reason"))?;
    let expected_revision = form.prior.ok_or_else(|| required("prior"))?;
    let expected_sha256 = form.prior_sha.clone().ok_or_else(|| required("prior"))?;
    caller.write(|tx| {
        let source = extraction::get(tx, &id, None)?.extraction.document_id;
        let replacement = form.record(tx, &source)?;
        let body = Correct { expected_revision, expected_sha256, replacement, reason };
        extraction::correct(tx, &id, &body, &key)
    })?;
    Ok(back(&case, &format!("valores/{id}"), "Dato corregido. Otra persona tiene que revisarlo."))
}
