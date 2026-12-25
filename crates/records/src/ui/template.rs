//! One form: what it asks, what it tells the other company, trying it and publishing it.
//!
//! Every change saves a new draft by itself. The published version stays in use until someone
//! publishes the draft, and every earlier version can be read and brought back.

use chrono::NaiveDate;
use serde::Deserialize;
use traza_cases::{Cases, digest_of};
use traza_db::{Key, Names};
use traza_kit::{Check, Digest, Error, Result, Str, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Section, Tone},
};

use super::{
    asked,
    conditions::{self, Known},
    paper, question,
    templates::{ROOT, notices, standing},
};
use crate::template::{
    self, About, Content, Context, Publish, SaveDraft, Template, TemplateStatus, usable,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/kyb-templates/{form}", one)
        .page("/kyb-templates/{form}/prueba", rehearse)
        .page("/kyb-templates/{form}/textos", texts)
        .form("/kyb-templates/{form}/textos", save_texts)
        .form("/kyb-templates/{form}/duenos", ask_owners)
        .form("/kyb-templates/{form}/publicacion", publish)
        .form("/kyb-templates/{form}/regreso", restore)
}

pub(super) fn href(id: &str, path: &str) -> String {
    let slash = if path.is_empty() || path.starts_with(['#', '?']) { "" } else { "/" };
    format!("{ROOT}/{id}{slash}{path}")
}

/// The page of one part of a form.
pub(super) fn part(form: &Template, title: impl Into<String>) -> Page {
    Page::new(title, Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb(ROOT, "Formularios")
        .crumb(href(&form.template_id, ""), &*form.content.name)
}

/// The version a person starts to edit from.
pub(super) fn editable(caller: &Caller, id: &str) -> Result<(Template, Known)> {
    caller
        .read(|tx| Ok((template::get(tx, id, None, false)?, Known::of(tx, caller.get::<Cases>())?)))
}

/// Saves one change as the new draft. `reason` tells the history what changed. A change that
/// leaves everything as it was saves nothing.
pub(super) fn change(
    caller: &Caller,
    (id, version): (&str, i64),
    key: &Key,
    reason: &str,
    edit: impl FnOnce(&mut Content) -> Result<()>,
) -> Result<()> {
    caller.write(|tx| {
        let prior = template::get(tx, id, Some(version), false)?;
        let mut content = prior.content.clone();
        edit(&mut content)?;
        if content == prior.content {
            return Ok(());
        }
        content.change_reason = Str::clip(reason);
        let body = SaveDraft { expected_revision: version, content };
        body.check()?;
        template::draft(tx, id, &body, key).map(drop)
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AtVersion {
    version: Option<i64>,
}

/// A command about the version in view.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Version {
    pub version: i64,
}
unchecked!(AtVersion, Version);

/// Everything the page of one form shows.
struct Opened {
    /// The version in view.
    form: Template,
    newest: i64,
    newest_status: TemplateStatus,
    /// The version that can be sent today.
    live: Option<Template>,
    /// Whether that version still accepts new requests.
    expired: bool,
    history: Vec<Template>,
    names: Names,
    manages: bool,
}

impl Opened {
    /// Only the newest version can change.
    fn edits(&self) -> bool {
        self.manages && self.form.revision == self.newest
    }

    fn href(&self, path: &str) -> String {
        href(&self.form.template_id, path)
    }
}

fn open(caller: &Caller, id: &str, version: Option<i64>) -> Result<Opened> {
    let manages = caller.can("kyb:template");
    caller.read(|tx| {
        let newest = template::get(tx, id, None, !manages)?;
        let form = match version {
            Some(version) if version != newest.revision => {
                template::get(tx, id, Some(version), !manages)?
            }
            _ => newest.clone(),
        };
        let live = match template::get(tx, id, None, true) {
            Ok(found) => Some(found),
            Err(error) if error.status() == 404 => None,
            Err(error) => return Err(error),
        };
        Ok(Opened {
            expired: live.as_ref().is_some_and(|live| usable(tx, &live.content).is_err()),
            history: if manages { template::history(tx, id, None, 100)?.items } else { Vec::new() },
            newest: newest.revision,
            newest_status: newest.status,
            names: tx.names()?,
            form,
            live,
            manages,
        })
    })
}

async fn one(caller: Caller, Path(id): Path<String>, Query(q): Query<AtVersion>) -> Out<Page> {
    let opened = open(&caller, &id, q.version)?;
    let form = &opened.form;
    let trial = if opened.form.revision == opened.newest {
        opened.href("prueba")
    } else {
        opened.href(&format!("prueba?version={}", form.revision))
    };
    let page = Page::new(&*form.content.name, Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb(ROOT, "Formularios")
        .actions(html! {
            (standing(opened.newest_status, opened.live.is_some()))
            (ui::btn(&trial, "Probarlo"))
        });
    let version = form.revision;
    let edits = opened.edits();
    Ok(page.body(html! {
        div.split {
            div.stack {
                (notice(&opened)?)
                (question::section(form, edits))
                (paper::section(form, edits))
                (owners(&opened, version))
                (reading(&opened))
            }
            aside.stack { (history(&opened)) }
        }
    }))
}

/// Where this version stands and the one thing to do about it.
fn notice(opened: &Opened) -> Result<Html> {
    let form = &opened.form;
    if form.revision != opened.newest {
        return Ok(ui::notice(
            Tone::Info,
            &format!(
                "Estás viendo la versión {}, del {}",
                form.revision,
                time::moment(form.updated_at)
            ),
            html! { div.row {
                (ui::small_btn(&opened.href(""), "Ver la versión actual"))
                @if opened.manages { (ui::form(&opened.href("regreso"), html! {
                    (ui::hidden("version", opened.newest))
                    (ui::hidden("from", form.revision))
                    button.btn.small type="submit" { "Volver a esta versión" }
                })) }
            } },
        ));
    }
    if form.status == TemplateStatus::Draft && opened.manages {
        let digest = digest_of(&form.content)?;
        let (title, text) = if opened.live.is_some() {
            (
                "Hay cambios sin publicar",
                "Las solicitudes nuevas siguen usando la versión publicada. Las que ya enviaste conservan la suya, también cuando publiques esta.",
            )
        } else {
            (
                "Es un borrador",
                "Nadie puede enviarlo todavía. Pruébalo y publícalo cuando esté listo.",
            )
        };
        return Ok(ui::notice(
            Tone::Review,
            title,
            html! {
                p { (text) }
                (ui::form(&opened.href("publicacion"), html! {
                    (ui::hidden("version", form.revision))
                    (ui::hidden("content", digest))
                    (ui::submit("Publicar este formulario"))
                }))
            },
        ));
    }
    if opened.expired {
        return Ok(ui::notice(
            Tone::Warn,
            "Ya no se puede enviar",
            html! {
                p { "Pasó la fecha hasta la que se podía usar." }
                @if opened.manages { div.row { (ui::small_btn(&opened.href("textos"), "Cambiar la fecha")) } }
            },
        ));
    }
    Ok(html! {})
}

fn owners(opened: &Opened, version: i64) -> Html {
    let asks = opened.form.content.request_ownership;
    html! {
        section id="duenos" {
            h2 { "Dueños de la empresa" }
            p {
                @if asks { "Se pide la lista de dueños con el porcentaje de cada uno." }
                @else { "No se pregunta quiénes son los dueños." }
            }
            @if opened.edits() {
                (ui::form(&opened.href("duenos"), html! {
                    (ui::hidden("version", version))
                    (ui::hidden("ask", !asks))
                    div.row { button.btn.small type="submit" {
                        @if asks { "Dejar de pedir los dueños" } @else { "Pedir los dueños" }
                    } }
                }))
            }
        }
    }
}

fn reading(opened: &Opened) -> Html {
    let content = &opened.form.content;
    let days = traza_kit::fmt::count(content.request_validity_days, "día", "días");
    html! {
        section id="textos" {
            div.row.between {
                h2 { "Lo que lee la otra empresa" }
                @if opened.edits() { (ui::small_btn(&opened.href("textos"), "Cambiar textos y plazos")) }
            }
            h3 { "Para qué se usará la información" }
            p style="white-space:pre-line" { (content.purpose_notice) }
            h3 { "Cuánto tiempo se guardará" }
            p style="white-space:pre-line" { (content.retention_notice) }
            h3 { "Qué declara quien firma" }
            p style="white-space:pre-line" { (content.attestation_text) }
            p.muted {
                "Cada enlace dura " (days) ", salvo que al crearlo se escriba otro plazo. "
                @if let Some(last) = content.valid_until { "El formulario se puede enviar hasta el " (time::date(last)) "." }
            }
        }
    }
}

fn history(opened: &Opened) -> Html {
    let entry = |item: &Template| {
        let title = html! {
            a href=(opened.href(&format!("?version={}", item.revision))) {
                @if item.status == TemplateStatus::Published { "Se publicó la versión " (item.revision) }
                @else { (item.content.change_reason) }
            }
        };
        let who = html! { (opened.names.of(&item.updated_by)) };
        (item.updated_at, title, Some(who))
    };
    let (some, rest) = opened.history.split_at(opened.history.len().min(6));
    let live = opened.live.as_ref();
    html! {
        section {
            h2 { "Estado" }
            p {
                @match live {
                    Some(live) => {
                        "Se envía la versión " (live.revision) ", publicada por " (opened.names.of(&live.updated_by))
                        " el " (time::date(live.updated_at.local_date())) "."
                    }
                    None => "Nunca se ha publicado.",
                }
            }
        }
        @if !some.is_empty() {
            section {
                h2 { "Cambios" }
                (ui::history(&some.iter().map(entry).collect::<Vec<_>>()))
                @if !rest.is_empty() {
                    (ui::more("Ver los anteriores", ui::history(&rest.iter().map(entry).collect::<Vec<_>>())))
                }
            }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Facts {
    version: Option<i64>,
    relationship: Option<Str<0, 300>>,
    jurisdiction: Option<Str<2, 100>>,
    activity: Option<Str<0, 300>>,
}
unchecked!(Facts);

/// What the other company would see for a case with some facts. Nothing written here is kept.
async fn rehearse(caller: Caller, Path(id): Path<String>, Query(q): Query<Facts>) -> Out<Page> {
    let manages = caller.can("kyb:template");
    let (form, known) = caller.read(|tx| {
        let form = template::get(tx, &id, q.version, !manages)?;
        Ok((form, Known::of(tx, caller.get::<Cases>())?))
    })?;
    let context = Context {
        relationship: q.relationship.unwrap_or_default(),
        jurisdiction: q.jurisdiction.unwrap_or_else(|| Str::clip("Colombia")),
        activity: q.activity.unwrap_or_default(),
    };
    let content = &form.content;
    let conditional = content.fields.iter().any(|field| !field.when.is_empty())
        || content.documents.iter().any(|paper| !paper.when.is_empty());
    let suggest = |about: About| known.values(about).to_vec();
    let facts = html! {
        section {
            h2 { "Datos del caso" }
            @if conditional {
                p.muted { "Cámbialos para ver qué se pide en cada caso." }
                (ui::swap_form(&href(&id, "prueba"), "#vista", html! { div.stack {
                    @if let Some(version) = q.version { (ui::hidden("version", version)) }
                    (ui::text("relationship", "Relación").value(&context.relationship).max(300).optional().suggest(suggest(About::Relationship)))
                    (ui::text("jurisdiction", "Lugar").value(&context.jurisdiction).max(100).suggest(suggest(About::Jurisdiction)))
                    (ui::text("activity", "Actividad").value(&context.activity).max(300).optional().suggest(suggest(About::Activity)))
                    div.row { button.btn type="submit" { "Probar con estos datos" } }
                } }))
            } @else {
                p.muted { "Este formulario pide lo mismo en todos los casos." }
            }
        }
    };
    let page = part(&form, "Así lo verá la otra empresa")
        .lead("Es una prueba. Lo que escribas aquí no se guarda ni se envía.");
    Ok(page.body(html! {
        div.split {
            div id="vista" { (asked::rehearsal(content, &content.applied_to(&context))) }
            aside { (facts) }
        }
    }))
}

async fn texts(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (form, _) = editable(&caller, &id)?;
    let content = &form.content;
    let body = ui::form(
        &href(&id, "textos"),
        html! {
            (ui::hidden("version", form.revision))
            (ui::text("name", "Nombre del formulario").value(&content.name).max(200))
            (notices(&content.purpose_notice, &content.retention_notice, &content.attestation_text))
            (ui::number("request_validity_days", "Días para responder").value(content.request_validity_days)
                .between(Some(1), Some(30)).hint("Se puede cambiar al crear cada enlace."))
            (ui::date("valid_until", "Último día en que se puede enviar").maybe(content.valid_until)
                .between(Some(time::today()), None::<NaiveDate>).optional()
                .hint("Sirve para recordar que hay que actualizarlo, por ejemplo cuando cambia una norma."))
            (ui::submit("Guardar en el borrador"))
        },
    );
    Ok(part(&form, "Textos y plazos").body(body))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Texts {
    version: i64,
    name: Str<3, 200>,
    purpose_notice: Str<20, 4000>,
    retention_notice: Str<20, 2000>,
    attestation_text: Str<20, 2000>,
    request_validity_days: i64,
    valid_until: Option<NaiveDate>,
}
unchecked!(Texts);

async fn save_texts(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Texts>,
) -> Out<Response> {
    change(&caller, (&id, form.version), &key, "Cambiaron los textos o los plazos.", |content| {
        content.name = form.name;
        content.purpose_notice = form.purpose_notice;
        content.retention_notice = form.retention_notice;
        content.attestation_text = form.attestation_text;
        content.request_validity_days = form.request_validity_days;
        content.valid_until = form.valid_until;
        Ok(())
    })?;
    Ok(redirect_with(href(&id, "#textos"), "Textos guardados en el borrador"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct AskOwners {
    version: i64,
    ask: bool,
}
unchecked!(AskOwners);

async fn ask_owners(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<AskOwners>,
) -> Out<Response> {
    let (reason, message) = if form.ask {
        ("Se empezó a pedir la lista de dueños.", "Ahora se piden los dueños")
    } else {
        ("Se dejó de pedir la lista de dueños.", "Ya no se piden los dueños")
    };
    change(&caller, (&id, form.version), &key, reason, |content| {
        content.request_ownership = form.ask;
        Ok(())
    })?;
    Ok(redirect_with(href(&id, "#duenos"), message))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Offer {
    version: i64,
    content: Digest,
}
unchecked!(Offer);

async fn publish(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Offer>,
) -> Out<Response> {
    let body = Publish { expected_revision: form.version, content_sha256: form.content };
    caller.write(|tx| template::publish(tx, &id, &body, &key))?;
    Ok(redirect_with(href(&id, ""), "Formulario publicado. Ya se puede enviar desde un caso."))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Return {
    version: i64,
    from: i64,
}
unchecked!(Return);

/// Brings back what an earlier version said, as a new draft.
async fn restore(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Return>,
) -> Out<Response> {
    let earlier = caller.read(|tx| template::get(tx, &id, Some(form.from), false))?.content;
    let reason = format!("Se volvió a lo que decía la versión {}.", form.from);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        let kept = content.change_reason.clone();
        *content = Content { change_reason: kept, ..earlier };
        Ok(())
    })?;
    Ok(redirect_with(href(&id, ""), "El borrador dice de nuevo lo mismo que esa versión"))
}

/// Nothing in this form has that name.
pub(super) fn gone() -> Error {
    Error::missing("KYB_TEMPLATE_PART_NOT_FOUND", "Eso ya no está en el formulario.")
}

pub(super) fn when(rules: &[template::Condition]) -> Html {
    html! { @if let Some(text) = conditions::words(rules) { span { (text) } } }
}
