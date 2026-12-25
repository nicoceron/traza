//! Forms sent to the other company from a case: the list, choosing one and handing over its link.

use serde::Deserialize;
use traza_cases::{Cases, ui::Sheet};
use traza_kit::{Check, Digest, Error, Identifier, Str, fmt, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Routes, html,
    ui::{self, Item, Tone},
};

use super::{href, inside, words};
use crate::{
    request::{self, CreateRequest, Email, Issued, Recipient, RequestView, Status},
    template::{self, Content, Requirements, Template},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/documentos/solicitudes/nueva", new)
        .form("/cases/{case}/documentos/solicitudes", create)
}

/// Whether someone may ask the other company for papers.
pub(super) fn allowed(caller: &Caller) -> bool {
    caller.can("kyb:request") && caller.can("case:write")
}

pub(super) fn section(sheet: &Sheet, requests: &[RequestView], caller: &Caller) -> Html {
    let case = &sheet.work.case_id;
    let ask = href(case, "solicitudes/nueva");
    html! {
        section id="solicitudes" {
            div.row.between {
                h2 { "Solicitudes a la otra empresa" }
                @if allowed(caller) && !requests.is_empty() { (ui::small_btn(&ask, "Pedir documentos")) }
            }
            @if requests.is_empty() {
                p.muted { "La otra empresa puede responder un formulario y entregar sus documentos con un enlace, sin tener cuenta en Traza." }
                @if allowed(caller) { div.row { (ui::btn(&ask, "Pedir documentos")) } }
            } @else {
                (ui::items(requests.iter().map(|view| entry(case, view))))
            }
        }
    }
}

fn entry(case: &str, view: &RequestView) -> Item {
    let request = &view.request;
    let day = |at: traza_kit::At| time::date(at.local_date());
    let until = request.expires_at.local_date();
    let when = match view.effective_status {
        Status::Issued | Status::Opened => {
            format!("El enlace {}", time::due(until, time::today()))
        }
        Status::Submitted => {
            request.submitted_at.map_or_else(String::new, |at| format!("Respondió el {}", day(at)))
        }
        Status::Revoked => {
            request.revoked_at.map_or_else(String::new, |at| format!("Se anuló el {}", day(at)))
        }
        Status::Expired => format!("Venció el {} sin respuesta", time::date(until)),
    };
    Item::new(href(case, &format!("solicitudes/{}", request.request_id)), &*request.template_name)
        .meta(&*request.recipient.organization)
        .meta(when)
        .aside(words::request(view.effective_status))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Choose {
    formulario: Option<Identifier>,
}
unchecked!(Choose);

async fn new(caller: Caller, Path(case): Path<String>, Query(q): Query<Choose>) -> Out<Page> {
    caller.require("kyb:request")?;
    caller.require("case:write")?;
    let (sheet, forms) = caller.read(|tx| {
        let sheet = Sheet::open(tx, &case, caller.get::<Cases>())?;
        let mut forms = template::list(tx, true, "", 200)?.items;
        forms.retain(|form| template::usable(tx, &form.content).is_ok());
        Ok((sheet, forms))
    })?;
    let chosen = match &q.formulario {
        Some(id) => forms.iter().find(|form| form.template_id == *id),
        None => forms.first().filter(|_| forms.len() == 1),
    };
    let page = inside(&sheet, "Pedir documentos")
        .lead("La otra empresa responde un formulario con un enlace que solo ella recibe.");
    let manages = caller.can("kyb:template");
    Ok(page.body(match chosen {
        Some(form) => compose(&sheet, form, forms.len() > 1, manages),
        None if forms.is_empty() => none(manages),
        None => choose(&sheet, &forms),
    }))
}

fn none(manages: bool) -> Html {
    ui::empty(
        "No hay un formulario listo para enviar",
        if manages {
            "Un formulario dice qué preguntas y qué documentos se piden. Crea uno y publícalo; después sirve para todos los casos."
        } else {
            "Pídele a quien administra los formularios que publique uno."
        },
        html! { @if manages {
            (ui::btn("/kyb-templates/nuevo", "Crear un formulario"))
            (ui::link_btn("/kyb-templates", "Ver los formularios"))
        } },
    )
}

/// `4 preguntas y 2 documentos`
pub(super) fn size(content: &Content) -> String {
    let mut parts = Vec::new();
    let (fields, papers) = (content.fields.len() as i64, content.documents.len() as i64);
    if fields > 0 {
        parts.push(fmt::count(fields, "pregunta", "preguntas"));
    }
    if papers > 0 {
        parts.push(fmt::count(papers, "documento", "documentos"));
    }
    if content.request_ownership {
        parts.push("la lista de dueños".into());
    }
    match parts.split_last() {
        Some((last, rest)) if !rest.is_empty() => format!("{} y {last}", rest.join(", ")),
        _ => parts.concat(),
    }
}

fn choose(sheet: &Sheet, forms: &[Template]) -> Html {
    html! {
        section {
            h2 { "Elige el formulario" }
            (ui::items(forms.iter().map(|form| {
                let path = format!("solicitudes/nueva?formulario={}", form.template_id);
                Item::new(href(&sheet.work.case_id, &path), &*form.content.name)
                    .body(excerpt(&form.content.purpose_notice, 160))
                    .meta(size(&form.content))
            })))
        }
    }
}

fn compose(sheet: &Sheet, form: &Template, others: bool, manages: bool) -> Html {
    let work = &sheet.work;
    let asked = form.content.applied_to(&request::facts(work));
    let subject = work.subject().and_then(|company| company.text("name"));
    let binding = format!("{}@{}:{}", form.template_id, form.revision, form.sha256);
    html! {
        div.split {
            section {
                h2 { (form.content.name) }
                @if asked.is_empty() {
                    (ui::note(Tone::Warn, "Nada de este formulario aplica a este caso", html! {
                        p { "Todo lo que pide depende de la relación, el lugar o la actividad, y los de este caso son otros." }
                        div.row { (ui::small_btn(&sheet.href(""), "Revisar los datos del caso")) }
                    }))
                } @else {
                    (sheet.form("documentos/solicitudes", html! {
                        (ui::hidden("template", binding))
                        (ui::text("organization", "Empresa que va a responder").maybe(subject).max(200))
                        (ui::text("name", "Persona que recibirá el enlace").max(200)
                            .hint("Alguien que pueda responder por la empresa."))
                        (ui::email("email", "Su correo").optional().autocomplete("off")
                            .hint("Solo sirve para prepararte el mensaje. Traza no envía correos."))
                        (ui::textarea("purpose", "Quién pide y para qué").max(1000)
                            .hint("Es lo primero que leerán. Di de qué empresa escribes.")
                            .placeholder("Escribimos de Oficina Clara. Queremos registrarte como proveedor y necesitamos confirmar los datos de la empresa."))
                        (ui::number("expires_in_days", "Días para responder")
                            .value(form.content.request_validity_days).between(Some(1), Some(30)))
                        (ui::submit("Crear enlace"))
                    }))
                }
            }
            aside.stack {
                (contents(&asked, &form.content))
                div.row {
                    @if others { (ui::link_btn(&href(&work.case_id, "solicitudes/nueva"), "Elegir otro formulario")) }
                    @if manages { (ui::link_btn(&format!("/kyb-templates/{}", form.template_id), "Cambiar el formulario")) }
                }
            }
        }
    }
}

/// What the other company will be asked in this case, and what does not apply.
fn contents(asked: &Requirements, content: &Content) -> Html {
    let left_out: Vec<_> = content
        .fields
        .iter()
        .filter(|field| asked.excluded_field_ids.contains(&field.field_id))
        .map(|field| &field.label)
        .chain(
            content
                .documents
                .iter()
                .filter(|paper| asked.excluded_document_keys.contains(&paper.document_key))
                .map(|paper| &paper.label),
        )
        .collect();
    html! {
        (outline(asked))
        @if !left_out.is_empty() {
            (ui::more(
                &fmt::count(left_out.len() as i64, "cosa que no aplica a este caso", "cosas que no aplican a este caso"),
                html! {
                    ul { @for label in &left_out { li { (label) } } }
                    p.muted { "Dependen de la relación, el lugar o la actividad del caso." }
                },
            ))
        }
    }
}

/// The questions and papers of a request, as a list.
pub(super) fn outline(asked: &Requirements) -> Html {
    let entry = |label: &str, required: bool| {
        html! { li { (label) @if !required { span.muted { " (opcional)" } } } }
    };
    html! {
        section {
            h2 { "Qué se le pide" }
            @if !asked.fields.is_empty() {
                h3 { "Preguntas" }
                ul { @for field in &asked.fields { (entry(&field.label, field.required)) } }
            }
            @if !asked.documents.is_empty() {
                h3 { "Documentos" }
                ul { @for paper in &asked.documents { (entry(&paper.label, paper.required)) } }
            }
            @if asked.request_ownership {
                h3 { "Dueños" }
                p { "Quiénes son los dueños de la empresa y con qué porcentaje." }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Ask {
    revision: i64,
    template: String,
    organization: Str<2, 200>,
    name: Str<2, 200>,
    email: Option<Email>,
    purpose: Str<10, 1000>,
    expires_in_days: i64,
}
unchecked!(Ask);

impl Ask {
    fn body(self, case: &str) -> traza_kit::Result<CreateRequest> {
        let parts = || {
            let (id, rest) = self.template.split_once('@')?;
            let (revision, sha) = rest.split_once(':')?;
            Some((Identifier::new(id).ok()?, revision.parse().ok()?, Digest::new(sha).ok()?))
        };
        let (template_id, template_revision, template_sha256) =
            parts().ok_or_else(|| Error::validation(None, "PARAMETERS_INVALID"))?;
        let body = CreateRequest {
            case_id: traza_cases::ident(case)?,
            expected_case_revision: self.revision,
            template_id,
            template_revision,
            template_sha256,
            recipient: Recipient {
                name: self.name,
                organization: self.organization,
                email: self.email,
            },
            purpose: self.purpose,
            expires_in_days: self.expires_in_days,
        };
        body.check()?;
        Ok(body)
    }
}

/// Creates the request and shows its link, which nobody can see again.
async fn create(caller: Caller, Path(case): Path<String>, Form(key, form): Form<Ask>) -> Out<Page> {
    let body = form.body(&case)?;
    let issued = caller.write(|tx| request::create(tx, &caller.app, &body, &key))?;
    let sheet = Sheet::load(&caller, &case)?;
    let local = matches!(caller.cfg.origin.host_str(), Some("localhost" | "127.0.0.1"));
    Ok(ready(&sheet, &issued, local))
}

fn ready(sheet: &Sheet, issued: &Issued, local: bool) -> Page {
    let request = &issued.request;
    let to = &request.recipient;
    let day = time::date(request.expires_at.local_date());
    let subject = format!("{} para {}", request.template_name, to.organization);
    let message = format!(
        "Hola, {}.\n\n{}\n\nPuedes responder y entregar los documentos en este enlace hasta el {day}.\n\n{}",
        to.name, request.purpose, issued.link
    );
    let path = format!("solicitudes/{}", request.request_id);
    let body = html! {
        div.stack.narrow {
            section {
                h2 { "Copia el enlace ahora" }
                p { "Por seguridad solo se muestra esta vez. Si se pierde, anula la solicitud y crea otra." }
                p { code style="overflow-wrap:anywhere" { (issued.link) } }
                div.row { (ui::copy(&issued.link, "Copiar enlace")) }
                @if local {
                    (ui::note(Tone::Warn, "Este enlace solo abre en este computador",
                        "Para que otra empresa lo use, Traza tiene que estar publicada en una dirección de internet."))
                }
            }
            section {
                h2 { "Envíalo tú" }
                p { "Traza no manda correos. Usa un canal en el que " (to.name) " te reconozca. No publiques el enlace, porque quien lo tenga puede responder." }
                blockquote.words { (message) }
                div.row {
                    (ui::copy(&message, "Copiar mensaje"))
                    @if let Some(email) = &to.email {
                        a.btn.small href=(words::mail(email.as_str(), &subject, &message)) { "Abrir en mi correo" }
                    }
                }
            }
            section {
                h2 { "Qué sigue" }
                p { "Aquí verás cuándo lo abren y cuándo responden. El caso tiene una tarea nueva para esperar la respuesta, que vence el " (day) "." }
                div.row { (ui::main_btn(&href(&sheet.work.case_id, &path), "Ver la solicitud")) }
            }
        }
    };
    inside(sheet, "El enlace está listo")
        .lead(format!("Es para {}, de {}.", to.name, to.organization))
        .body(body)
}
