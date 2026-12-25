//! The steps of an answer: questions, owners, documents, and a last look before signing.
//!
//! Everything written is kept as it goes. Nothing is refused for being incomplete until the last
//! step, which says exactly what is missing and leads there.

use std::collections::BTreeMap;

use http::{HeaderName, StatusCode};
use serde::Deserialize;
use traza_db::Key;
use traza_kit::{Digest, Error, Result, Str, error::explain, time, unchecked};
use traza_web::{
    Fault, Form, Html, Out, Page, Path, Query, Response, Routes, Upload,
    axum::{
        extract::{DefaultBodyLimit, FromRequest, Request},
        handler::Handler,
        response::IntoResponse,
        routing::get,
    },
    html, redirect, redirect_with,
    ui::{self, Mark, Section, Tone},
};

use super::{
    asked::{self, as_of, rules},
    files_form, owners,
    parties::{self, Listed},
    request::answer,
    submit::{DOOR, exit, moment, visit},
};
use crate::{
    answers::{self, Problem},
    api::{
        documents::{UPLOAD_BODY, arrived},
        portal::{receive, withdraw},
    },
    inspect::Media,
    intake::Incoming,
    portal::{self, Answers, Attestation, PortalFile, PortalView, SaveAnswers, Submit},
    slug::Slug,
    template::{Requirements, Wanted},
    visitor::Visitor,
};

pub(super) fn routes() -> Routes {
    let room = DefaultBodyLimit::max(UPLOAD_BODY);
    Routes::new()
        .page("/submit/preguntas", questions)
        .form("/submit/preguntas", save_questions)
        .form("/submit/preguntas/borrador", draft_questions)
        .page("/submit/duenos", holders)
        .form("/submit/duenos", save_holders)
        .form("/submit/duenos/borrador", draft_holders)
        .route("/submit/documentos", get(papers).post(add_paper.layer(room)))
        .form("/submit/documentos/{document}/retiro", drop_paper)
        .page("/submit/enviar", review)
        .form("/submit/enviar", sign)
}

/// A part of the answer. Each request only has the parts it needs, and always the last one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Step {
    Questions,
    Owners,
    Papers,
    Review,
}

impl Step {
    pub fn of(asked: &Requirements) -> Vec<Self> {
        let mut steps = Vec::new();
        if !asked.fields.is_empty() {
            steps.push(Self::Questions);
        }
        if asked.request_ownership {
            steps.push(Self::Owners);
        }
        if !asked.documents.is_empty() {
            steps.push(Self::Papers);
        }
        steps.push(Self::Review);
        steps
    }

    pub const fn path(self) -> &'static str {
        match self {
            Self::Questions => "/submit/preguntas",
            Self::Owners => "/submit/duenos",
            Self::Papers => "/submit/documentos",
            Self::Review => "/submit/enviar",
        }
    }

    const fn label(self) -> &'static str {
        match self {
            Self::Questions => "Preguntas",
            Self::Owners => "Dueños",
            Self::Papers => "Documentos",
            Self::Review => "Revisar y enviar",
        }
    }

    /// The part `by` places away from this one, or the door when there is none.
    fn beside(self, asked: &Requirements, by: isize) -> &'static str {
        let steps = Self::of(asked);
        let at = steps.iter().position(|step| *step == self);
        let other = at.and_then(|at| at.checked_add_signed(by)).and_then(|at| steps.get(at));
        other.map_or(DOOR, |step| step.path())
    }
}

/// A page of the answer. Whoever already sent it, or was not asked for this part, goes to the
/// door instead.
fn show(visitor: &Visitor, step: Step, body: impl FnOnce(&PortalView) -> Html) -> Out<Response> {
    visit(visitor, |view, _| {
        let steps = Step::of(&view.requirements);
        let Some(at) = steps.iter().position(|item| *item == step) else { return redirect(DOOR) };
        if view.receipt.is_some() {
            return redirect(DOOR);
        }
        let labels: Vec<_> = steps.iter().map(|step| step.label()).collect();
        let body = html! {
            (ui::steps(&labels, at))
            div.narrow { (body(view)) }
            div.narrow {
                p.muted { "Lo que escribes se guarda solo. Puedes volver con el mismo enlace hasta el " (moment(view.expires_at)) "." }
                (exit("Salir en este computador"))
            }
        };
        Page::new(step.label(), Section::None)
            .plain()
            .crumb(DOOR, &*view.template_name)
            .script("documentos.js")
            .script("submit.js")
            .body(body)
            .into_response()
    })
}

/// Whether to point out what is missing, for whoever comes back from the last step.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Look {
    #[serde(default)]
    faltan: bool,
}
unchecked!(Look);

fn problems(view: &PortalView) -> Vec<Problem> {
    let kept: Vec<_> =
        view.documents.iter().filter(|file| file.state != "removed").cloned().collect();
    answers::problems(&view.requirements, &view.draft, &kept)
}

/// A form that keeps itself while the person writes, and still sends without the script.
fn kept_form(step: Step, view: &PortalView, body: Html) -> Html {
    let path = step.path();
    html! {
        form.fields method="post" action=(path) novalidate autocomplete="off"
            data-autosave=(format!("{path}/borrador")) {
            (ui::hidden("_key", Key::random().as_str()))
            // Browsers restore old values of fields when going back, and this one must be new.
            input type="hidden" name="version" value=(view.draft_version) autocomplete="off";
            (body)
            p.muted data-saved role="status" {}
            (onward(step, view, "Continuar"))
        }
    }
}

fn onward(step: Step, view: &PortalView, text: &str) -> Html {
    html! {
        div.row {
            button.btn.main type="submit" { (text) }
            (ui::link_btn(step.beside(&view.requirements, -1), "Atrás"))
        }
    }
}

async fn questions(visitor: Visitor, Query(q): Query<Look>) -> Out<Response> {
    show(&visitor, Step::Questions, |view| {
        let problems = problems(view);
        let wrong = |field: &str, value: &str| {
            let mut found = problems.iter().filter(|problem| Step::to(problem) == Step::Questions);
            let code = found.find(|problem| problem.key == field)?.code;
            // An empty answer is only pointed out once the person has tried to send.
            (q.faltan || !value.is_empty()).then_some(code)
        };
        let fields = html! {
            @for field in &view.requirements.fields {
                @let value = view.draft.values.get(&field.field_id).map_or("", |value| value.as_str());
                (asked::question(field, value, wrong(&field.field_id, value)))
            }
        };
        kept_form(Step::Questions, view, fields)
    })
}

/// The answers of a page, by the name of their control.
#[derive(Deserialize)]
#[serde(transparent)]
struct Written(BTreeMap<String, String>);
unchecked!(Written);

/// Keeps one part of the answer over what was already there.
fn keep(
    visitor: &Visitor,
    version: i64,
    key: &Key,
    edit: impl FnOnce(&PortalView, &mut Answers) -> Result<()>,
) -> Result<i64> {
    let session = visitor.session()?;
    let view = visitor.look()?;
    let mut content = view.draft.clone();
    edit(&view, &mut content)?;
    if version == view.draft_version && content == view.draft {
        return Ok(version);
    }
    let body = SaveAnswers { expected_version: version, content };
    visitor.app.db.write(&visitor.who, |tx| portal::save(tx, session, &body, key))
}

fn keep_questions(visitor: &Visitor, written: &Written, key: &Key) -> Result<i64> {
    let version = written.0.get("version").and_then(|text| text.parse().ok());
    let version = version.ok_or_else(|| Error::validation(None, "PARAMETERS_INVALID"))?;
    let kept = keep(visitor, version, key, |view, content| {
        for field in &view.requirements.fields {
            let name = asked::name(&field.field_id);
            let text = written.0.get(&name).map_or("", String::as_str).replace("\r\n", "\n");
            let value = Str::new(text)
                .map_err(|code| Error::refused(Some(name), "REQUEST_VALIDATION_FAILED", code))?;
            if value.is_empty() {
                content.values.remove(&field.field_id);
            } else {
                content.values.insert(field.field_id.clone(), value);
            }
        }
        Ok(())
    });
    kept.map_err(|error| match error.field().map(asked::name) {
        Some(name) if error.is("KYB_FIELD_TOO_LONG") => error.on(name),
        _ => error,
    })
}

/// Tells the page which version it now holds.
fn saved(version: i64) -> Response {
    let header = (HeaderName::from_static("x-version"), version.to_string());
    (StatusCode::NO_CONTENT, [header]).into_response()
}

async fn save_questions(visitor: Visitor, Form(key, form): Form<Written>) -> Out<Response> {
    keep_questions(&visitor, &form, &key)?;
    after(&visitor, Step::Questions)
}

async fn draft_questions(visitor: Visitor, Form(_, form): Form<Written>) -> Out<Response> {
    Ok(saved(keep_questions(&visitor, &form, &Key::random())?))
}

/// Goes on to the next part.
fn after(visitor: &Visitor, step: Step) -> Out<Response> {
    Ok(redirect(step.beside(&visitor.look()?.requirements, 1)))
}

async fn holders(visitor: Visitor, Query(_): Query<Look>) -> Out<Response> {
    show(&visitor, Step::Owners, |view| {
        let fields = html! {
            p { "Escribe quiénes son los dueños de " strong { (view.recipient_organization) } " y qué porcentaje tiene cada uno. Si el dueño es otra empresa, agrega también a los dueños de esa empresa." }
            (as_of(view.draft.ownership_as_of))
            (parties::editor(&view.draft.ownership))
        };
        kept_form(Step::Owners, view, fields)
    })
}

fn keep_holders(visitor: &Visitor, form: &Listed, draft: bool, key: &Key) -> Result<i64> {
    let version = form.version.ok_or_else(|| Error::validation(None, "PARAMETERS_INVALID"))?;
    keep(visitor, version, key, |view, content| {
        content.ownership = form.table(&view.recipient_organization, draft)?;
        content.ownership_as_of = form.as_of;
        Ok(())
    })
}

async fn save_holders(visitor: Visitor, Form(key, form): Form<Listed>) -> Out<Response> {
    keep_holders(&visitor, &form, false, &key)?;
    after(&visitor, Step::Owners)
}

async fn draft_holders(visitor: Visitor, Form(_, form): Form<Listed>) -> Out<Response> {
    Ok(saved(keep_holders(&visitor, &form, true, &Key::random())?))
}

async fn papers(visitor: Visitor, Query(_): Query<Look>) -> Out<Response> {
    show(&visitor, Step::Papers, |view| {
        html! {
            div.stack {
                @for wanted in &view.requirements.documents { (paper(view, wanted)) }
                @if !view.scanner_configured {
                    p.muted { "Quien recibe estos archivos no tiene antivirus en Traza. Sube solo los tuyos." }
                }
                div.row {
                    (ui::main_btn(Step::Papers.beside(&view.requirements, 1), "Continuar"))
                    (ui::link_btn(Step::Papers.beside(&view.requirements, -1), "Atrás"))
                }
            }
        }
    })
}

fn paper(view: &PortalView, wanted: &Wanted) -> Html {
    let key = &wanted.document_key;
    let sent: Vec<_> = view
        .documents
        .iter()
        .filter(|file| file.requirement_key == *key && file.state != "removed")
        .collect();
    let room = wanted.max_files.saturating_sub(sent.iter().filter(|file| file.counts()).count());
    let busy = sent.iter().any(|file| matches!(file.state, "received" | "scanning"));
    let accept = Media::accept(&wanted.accepted_media_types);
    html! {
        section id=(key) {
            h2 { (wanted.label) @if !wanted.required { span.muted { " (opcional)" } } }
            @if !wanted.description.is_empty() { p { (wanted.description) } }
            @if !sent.is_empty() {
                ul.items id={ "recibidos-" (key) } data-poll=[busy.then_some("2000")] {
                    @for file in &sent { (kept_file(file)) }
                }
            }
            @if room > 0 {
                (files_form(Step::Papers.path(), Some(room), html! {
                    (ui::hidden("slot", key))
                    (ui::file("archivo", &format!("Archivo para «{}»", wanted.label), &accept).hint(rules(wanted)))
                    (ui::submit("Subir archivo"))
                    ul.items data-envios hidden {}
                }))
            } @else {
                p.muted { "Para cambiarlo, quita primero el archivo que subiste." }
            }
        }
    }
}

fn kept_file(file: &PortalFile) -> Html {
    let name = file.display_name.as_deref().unwrap_or("Archivo");
    let state = match file.state {
        "received" | "scanning" => ui::mark(Mark::Half, "Revisando el archivo"),
        "infected" => ui::mark(Mark::Stop, "Tiene un programa dañino"),
        _ => ui::mark(Mark::Full, "Recibido"),
    };
    html! {
        li {
            div {
                h3 { (name) }
                div.meta { span { (traza_kit::fmt::bytes(file.size_bytes)) } (state) }
                @if file.state == "infected" { p.error { (explain("DOCUMENT_INFECTED").unwrap_or_default()) } }
            }
            div.aside {
                form method="post" action=(format!("{}/{}/retiro", Step::Papers.path(), file.document_id)) {
                    (ui::hidden("_key", Key::random().as_str()))
                    button.btn.small.quiet type="submit" aria-label={ "Quitar " (name) } { "Quitar" }
                }
            }
        }
    }
}

/// Reads the file only after checking the session, so strangers cannot fill the memory.
async fn add_paper(visitor: Visitor, request: Request) -> Out<Response> {
    let session = visitor.session()?;
    visitor.look()?;
    let on = |error: Error| error.on("archivo");
    let upload: Result<Upload, Fault> = Upload::from_request(request, &visitor.app).await;
    let upload = arrived(upload).map_err(on)?;
    let slot = Slug::new(upload.text("slot").unwrap_or_default());
    let slot = slot.map_err(|_| portal::not_requested())?;
    let file = Incoming::new(upload.file("archivo")?).map_err(on)?;
    let place = format!("{}#{slot}", Step::Papers.path());
    receive(&visitor.app, &visitor.who, session, slot, &file, &upload.key).await.map_err(on)?;
    Ok(redirect_with(place, "Archivo guardado"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Nothing);

async fn drop_paper(
    visitor: Visitor,
    Path(id): Path<String>,
    Form(key, _): Form<Nothing>,
) -> Out<Response> {
    withdraw(&visitor, visitor.session()?, &id, &key).await?;
    Ok(redirect_with(Step::Papers.path(), "Archivo quitado"))
}

impl Step {
    /// Where a person fixes a problem.
    fn to(problem: &Problem) -> Self {
        match problem.code {
            code if code.starts_with("DOCUMENT_") => Self::Papers,
            code if code.starts_with("OWNERSHIP_") => Self::Owners,
            _ => Self::Questions,
        }
    }
}

/// Holders written without a share. The contract accepts them, but nobody means to send that.
fn without_share(view: &PortalView) -> Vec<&str> {
    let table = &view.draft.ownership;
    let holds = |id: &Slug| table.holdings.iter().any(|held| held.holder == *id);
    table.parties.iter().filter(|party| !holds(&party.party_id)).map(|party| &*party.name).collect()
}

async fn review(visitor: Visitor) -> Out<Response> {
    show(&visitor, Step::Review, |view| {
        let problems = problems(view);
        let pending =
            if view.requirements.request_ownership { without_share(view) } else { Vec::new() };
        html! {
            div.stack {
                @if !problems.is_empty() || !pending.is_empty() { (missing(view, &problems, &pending)) }
                (written(view))
                @if problems.is_empty() && pending.is_empty() { (signature(view)) }
            }
        }
    })
}

fn missing(view: &PortalView, problems: &[Problem], pending: &[&str]) -> Html {
    let asked = &view.requirements;
    let entry = |problem: &Problem| {
        let step = Step::to(problem);
        let label = match step {
            Step::Questions => asked
                .fields
                .iter()
                .find(|field| *field.field_id == *problem.key)
                .map(|field| field.label.as_str()),
            Step::Papers => asked
                .documents
                .iter()
                .find(|paper| *paper.document_key == *problem.key)
                .map(|paper| paper.label.as_str()),
            _ => Some("Dueños"),
        };
        let anchor = match step {
            Step::Questions => format!("?faltan=true#{}", asked::name(&problem.key)),
            Step::Papers => format!("#{}", problem.key),
            _ => String::new(),
        };
        html! {
            li {
                a href={ (step.path()) (anchor) } { (label.unwrap_or("Una respuesta")) } br;
                (explain(problem.code).unwrap_or("Revisa esta respuesta."))
            }
        }
    };
    ui::note(
        Tone::Warn,
        "Falta algo antes de enviar",
        html! {
            ul {
                @for problem in problems { (entry(problem)) }
                @for name in pending {
                    li { a href=(Step::Owners.path()) { "Dueños" } br; "Falta el porcentaje de " (name) "." }
                }
            }
        },
    )
}

/// Everything written so far, with a way back to each part.
fn written(view: &PortalView) -> Html {
    let (asked, draft) = (&view.requirements, &view.draft);
    let rows = asked.fields.iter().map(|field| {
        let value = draft.values.get(&field.field_id).map_or("", |value| value.as_str());
        (field.label.to_string(), answer(field, value))
    });
    let heading = |step: Step, text: &str| {
        html! {
            div.row.between { h2 { (text) } (ui::small_btn(step.path(), "Cambiar")) }
        }
    };
    html! {
        @if !asked.fields.is_empty() {
            section { (heading(Step::Questions, "Tus respuestas")) (ui::facts_lines(rows)) }
        }
        @if asked.request_ownership {
            section {
                (heading(Step::Owners, "Los dueños"))
                @if draft.ownership.parties.is_empty() {
                    p.muted { "No has escrito ninguno." }
                } @else {
                    @if let Some(day) = draft.ownership_as_of { p.muted { "A la fecha del " (time::date(day)) "." } }
                    (owners::chart(&draft.ownership, &view.recipient_organization))
                }
            }
        }
        @if !asked.documents.is_empty() {
            section {
                (heading(Step::Papers, "Tus documentos"))
                ul { @for paper in &asked.documents {
                    @let files = view.documents.iter().filter(|file| file.requirement_key == paper.document_key && file.state != "removed");
                    @let names: Vec<_> = files.filter_map(|file| file.display_name.as_deref()).collect();
                    li {
                        strong { (paper.label) } br;
                        @if names.is_empty() { span.muted { "Sin archivo" } } @else { (names.join(", ")) }
                    }
                } }
            }
        }
    }
}

fn signature(view: &PortalView) -> Html {
    html! {
        section {
            h2 { "Firma y envía" }
            blockquote { (view.attestation_text) }
            (ui::form(Step::Review.path(), html! {
                (ui::hidden("version", view.draft_version))
                (ui::hidden("sha", &view.draft_sha256))
                (ui::text("signer_name", "Tu nombre completo").max(200).autocomplete("name"))
                (ui::text("signer_role", "Tu cargo").max(200).placeholder("Representante legal").autocomplete("organization-title"))
                (ui::check("accepted", "Acepto esta declaración en nombre de la empresa", false, None))
                p { "Al enviar ya no podrás cambiar nada. Recibirás un comprobante con la copia de lo que entregaste." }
                (onward(Step::Review, view, "Firmar y enviar"))
            }))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Signature {
    version: i64,
    sha: Digest,
    signer_name: Str<3, 200>,
    signer_role: Str<2, 200>,
    #[serde(default)]
    accepted: bool,
}
unchecked!(Signature);

async fn sign(visitor: Visitor, Form(key, form): Form<Signature>) -> Out<Response> {
    if !form.accepted {
        return Err(Error::validation(Some("accepted".into()), "KYB_ATTESTATION_REQUIRED").into());
    }
    let session = visitor.session()?;
    let body = Submit {
        expected_draft_version: form.version,
        draft_sha256: form.sha,
        attestation: Attestation {
            signer_name: form.signer_name,
            signer_role: form.signer_role,
            accepted: true,
        },
    };
    visitor.app.db.write(&visitor.who, |tx| portal::submit(tx, session, &body, &key))?;
    Ok(redirect(DOOR))
}
