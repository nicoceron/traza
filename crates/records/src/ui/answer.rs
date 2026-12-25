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
    Form, Html, Out, Page, Query, Response, Routes,
    axum::{response::IntoResponse, routing::get},
    html, redirect,
    ui::{self, Section, Tone},
};

use super::{
    asked::{self, as_of},
    chart::chart,
    parties::{self, Listed},
    request::answer,
    submit::{DOOR, alive, exit, moment, outside, saves_itself, visit},
};
use crate::{
    answers::{self, Problem},
    portal::{self, Answers, PortalView, SaveAnswers},
    slug::Slug,
    submission::{self, Attestation, Submit},
    template::Requirements,
    visitor::Visitor,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .route("/submit/preguntas", outside(get(questions).post(save_questions)))
        .form("/submit/preguntas/borrador", draft_questions)
        .route("/submit/duenos", outside(get(holders).post(save_holders)))
        .form("/submit/duenos/borrador", draft_holders)
        .route("/submit/enviar", outside(get(review).post(sign)))
}

/// A part of the answer. Each request only has the parts it needs, and always the last one.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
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

    /// The part that an address belongs to.
    pub fn at(path: &str) -> Option<Self> {
        let all = [Self::Questions, Self::Owners, Self::Papers, Self::Review];
        all.into_iter().find(|step| path.starts_with(step.path()))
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
    pub fn beside(self, asked: &Requirements, by: isize) -> &'static str {
        let steps = Self::of(asked);
        let at = steps.iter().position(|step| *step == self);
        let other = at.and_then(|at| at.checked_add_signed(by)).and_then(|at| steps.get(at));
        other.map_or(DOOR, |step| step.path())
    }
}

/// A page of the answer. Whoever already sent it, or was not asked for this part, goes to the
/// door instead.
pub(super) fn show(
    visitor: &Visitor,
    step: Step,
    body: impl FnOnce(&PortalView) -> Html,
) -> Out<Response> {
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
            div.narrow { (exit(html! {
                @if step != Step::Review { (saves_itself("Lo que escribes o subes se guarda solo.")) }
                "Puedes volver con el mismo enlace hasta el " (moment(view.expires_at)) ". Si este equipo no es tuyo, cierra el formulario antes de irte."
            }, "Cerrar el formulario")) }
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
pub(super) struct Look {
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
fn saved(visitor: &Visitor, version: i64) -> Out<Response> {
    let header = (HeaderName::from_static("x-version"), version.to_string());
    alive(visitor, (StatusCode::NO_CONTENT, [header]))
}

async fn save_questions(visitor: Visitor, Form(key, form): Form<Written>) -> Out<Response> {
    keep_questions(&visitor, &form, &key)?;
    // What is missing can wait until the end. What is wrong is easier to fix right here.
    let view = visitor.look()?;
    let written = |problem: &&Problem| view.draft.values.keys().any(|key| **key == *problem.key);
    if let Some(wrong) = problems(&view).iter().find(written) {
        let place = asked::name(&wrong.key);
        return Ok(redirect(format!("{}#{place}", Step::Questions.path())));
    }
    after(&visitor, Step::Questions)
}

async fn draft_questions(visitor: Visitor, Form(_, form): Form<Written>) -> Out<Response> {
    saved(&visitor, keep_questions(&visitor, &form, &Key::random())?)
}

/// Goes on to the next part.
fn after(visitor: &Visitor, step: Step) -> Out<Response> {
    Ok(redirect(step.beside(&visitor.look()?.requirements, 1)))
}

async fn holders(visitor: Visitor, Query(_): Query<Look>) -> Out<Response> {
    show(&visitor, Step::Owners, |view| {
        let fields = html! {
            p { "Escribe quiénes son los dueños de " strong { (view.recipient_organization) } " y qué porcentaje tiene cada uno. Si uno de ellos es otra empresa, agrega también a sus dueños y escribe de qué empresa lo son." }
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
    if let Err(error) = keep_holders(&visitor, &form, false, &key) {
        // The script keeps every row as it is written. Without it, this is the moment.
        if !visitor.scripted {
            keep_holders(&visitor, &form, true, &Key::random()).ok();
        }
        return Err(error.into());
    }
    after(&visitor, Step::Owners)
}

async fn draft_holders(visitor: Visitor, Form(_, form): Form<Listed>) -> Out<Response> {
    saved(&visitor, keep_holders(&visitor, &form, true, &Key::random())?)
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
        let pending = pending(view);
        html! {
            div.stack {
                @if !pending.is_empty() { (missing(&pending)) }
                (written(view))
                @if pending.is_empty() { (signature(view)) }
            }
        }
    })
}

/// Something to fix before sending, and where.
struct Pending {
    step: Step,
    label: String,
    address: String,
    why: String,
}

/// Everything to fix, in the order of the steps.
fn pending(view: &PortalView) -> Vec<Pending> {
    let asked = &view.requirements;
    let owners = |why: String| Pending {
        step: Step::Owners,
        label: Step::Owners.label().into(),
        address: Step::Owners.path().into(),
        why,
    };
    let known = |problem: &Problem| {
        let why = match problem.code {
            "FIELD_REQUIRED" => "Falta la respuesta.",
            code => explain(code).unwrap_or("Revisa esta respuesta."),
        };
        let step = Step::to(problem);
        let (label, anchor) = match step {
            Step::Questions => {
                let mut fields = asked.fields.iter();
                let field = fields.find(|field| *field.field_id == *problem.key);
                let anchor = format!("?faltan=true#{}", asked::name(&problem.key));
                (field.map(|field| field.label.as_str()), anchor)
            }
            Step::Papers => {
                let mut papers = asked.documents.iter();
                let paper = papers.find(|paper| *paper.document_key == *problem.key);
                (paper.map(|paper| paper.label.as_str()), format!("#{}", problem.key))
            }
            _ => return owners(why.into()),
        };
        let label = label.unwrap_or("Una respuesta").into();
        Pending { step, label, address: format!("{}{anchor}", step.path()), why: why.into() }
    };
    let mut pending: Vec<_> = problems(view).iter().map(known).collect();
    if asked.request_ownership {
        let without = without_share(view).into_iter();
        pending.extend(without.map(|name| owners(format!("Falta el porcentaje de {name}."))));
    }
    pending.sort_by_key(|item| item.step);
    pending
}

fn missing(pending: &[Pending]) -> Html {
    let mut places = pending.chunk_by(|one, next| one.address == next.address).peekable();
    let first = places.peek().and_then(|place| place.first());
    ui::note(
        Tone::Warn,
        "Falta algo antes de enviar",
        html! {
            ul {
                @for place in places.clone() {
                    li {
                        a href=(place[0].address) { (place[0].label) }
                        @for item in place { br; (item.why) }
                    }
                }
            }
            @if let Some(first) = first {
                div.row { (ui::main_btn(&first.address, "Completar lo que falta")) }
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
                    (chart(&draft.ownership, &view.recipient_organization))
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
                        strong { (paper.label) }
                        @if names.is_empty() { br; span.muted { "Sin archivo" } }
                        @for name in names { br; (name) }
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
    visitor.app.db.write(&visitor.who, |tx| submission::submit(tx, session, &body, &key))?;
    Ok(redirect(DOOR))
}
