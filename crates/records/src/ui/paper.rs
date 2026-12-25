//! The documents a form asks for: the list, adding, changing, ordering and dropping them.

use serde::Deserialize;
use traza_kit::{Check, Error, List, Result, Str, fmt, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice},
};

use super::{
    conditions::{self, Known},
    order::{Move, buttons},
    template::{Version, change, editable, gone, href, part, when},
    templates::usual_kinds,
};
use crate::{
    extraction::Label,
    inspect::Media,
    slug::Slug,
    template::{Condition, Content, Paper, Template},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/kyb-templates/{form}/documentos", new)
        .form("/kyb-templates/{form}/documentos", add)
        .page("/kyb-templates/{form}/documentos/{paper}", one)
        .form("/kyb-templates/{form}/documentos/{paper}", save)
        .form("/kyb-templates/{form}/documentos/{paper}/orden", reorder)
        .form("/kyb-templates/{form}/documentos/{paper}/retiro", remove)
}

pub(super) fn section(form: &Template, edits: bool) -> Html {
    let papers = &form.content.documents;
    let path = |rest: &str| href(&form.template_id, &format!("documentos{rest}"));
    html! {
        section id="documentos" {
            div.row.between {
                h2 { "Documentos" }
                @if edits { (ui::small_btn(&path(""), "Agregar un documento")) }
            }
            @if papers.is_empty() {
                p.muted { "Este formulario no pide documentos." }
            } @else {
                ul.items {
                    @for (at, paper) in papers.iter().enumerate() {
                        @let own = path(&format!("/{}", paper.document_key));
                        li id={ "documento-" (paper.document_key) } {
                            div {
                                h3 { @if edits { a href=(own) { (paper.label) } } @else { (paper.label) } }
                                @if !paper.description.is_empty() { p { (paper.description) } }
                                div.meta {
                                    span { (Media::names(&paper.accepted_media_types)) }
                                    @if paper.max_files > 1 { span { "Hasta " (fmt::int(paper.max_files as i64)) " archivos" } }
                                    span { @if paper.required { "Obligatorio" } @else { "Opcional" } }
                                    (when(&paper.when))
                                }
                            }
                            @if edits {
                                div.aside { (buttons(&format!("{own}/orden"), form.revision, &paper.label, (at, papers.len()))) }
                            }
                        }
                    }
                }
            }
        }
    }
}

fn editor(form: &Template, paper: Option<&Paper>, known: &Known) -> Html {
    let path =
        paper.map_or_else(|| "documentos".into(), |p| format!("documentos/{}", p.document_key));
    let kinds = paper.map_or_else(usual_kinds, |paper| paper.accepted_media_types.clone());
    let kinds: Vec<_> = kinds.iter().map(|kind| kind.as_str()).collect();
    let offered = Media::ALL.iter().map(|kind| {
        let name = kind.label();
        let name = if kind.image() { format!("Foto en {name}") } else { name.to_owned() };
        Choice::new(kind.as_str(), name)
    });
    let rules = paper.map_or(&[][..], |paper| &paper.when);
    ui::form(
        &href(&form.template_id, &path),
        html! {
            (ui::hidden("version", form.revision))
            (ui::text("label", "Documento").maybe(paper.map(|p| &p.label)).max(200)
                .placeholder("Certificado de existencia y representación legal"))
            (ui::text("description", "Cómo debe ser").maybe(paper.map(|p| &p.description)).max(500).optional()
                .hint("Por ejemplo, quién lo expide y de cuándo puede ser."))
            (ui::multi("kinds[]", "Qué archivos aceptas", &offered.collect::<Vec<_>>(), &kinds))
            (ui::number("max_files", "Cuántos archivos pueden subir como máximo")
                .value(paper.map_or(1, |p| p.max_files)).between(Some(1), Some(5)))
            (ui::check("required", "Es obligatorio entregarlo", paper.is_none_or(|p| p.required), None))
            (conditions::editor(rules, known))
            div.row {
                button.btn.main type="submit" { @if paper.is_some() { "Guardar documento" } @else { "Agregar documento" } }
                @if paper.is_none() {
                    button.btn type="submit" name="another" value="true" { "Agregarlo y escribir otro" }
                }
            }
        },
    )
}

async fn new(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (form, known) = editable(&caller, &id)?;
    Ok(part(&form, "Agregar un documento").body(editor(&form, None, &known)))
}

/// Where a paper is in the page of its form.
fn anchor(key: &str) -> String {
    format!("#documento-{key}")
}

fn find(content: &Content, key: &str) -> Result<usize> {
    content.documents.iter().position(|paper| *paper.document_key == *key).ok_or_else(gone)
}

async fn one(caller: Caller, Path((id, key)): Path<(String, String)>) -> Out<Page> {
    let (form, known) = editable(&caller, &id)?;
    let paper = &form.content.documents[find(&form.content, &key)?];
    let drop = ui::form(
        &href(&id, &format!("documentos/{key}/retiro")),
        html! {
            (ui::hidden("version", form.revision))
            p.muted { "Quitarlo solo cambia el borrador. Las solicitudes ya enviadas lo conservan." }
            div.row { button.btn.danger type="submit" { "Quitar este documento" } }
        },
    );
    Ok(part(&form, &*paper.label).body(html! {
        (editor(&form, Some(paper), &known))
        (drop)
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Written {
    version: i64,
    label: Label,
    #[serde(default)]
    description: Str<0, 500>,
    #[serde(default, rename = "kinds[]")]
    kinds: Vec<Media>,
    max_files: usize,
    #[serde(default)]
    required: bool,
    #[serde(default)]
    relationship: String,
    #[serde(default)]
    jurisdiction: String,
    #[serde(default)]
    activity: String,
    #[serde(default)]
    another: bool,
}
unchecked!(Written);

impl Written {
    fn paper(&self, document_key: Slug, prior: &[Condition]) -> Result<Paper> {
        let kinds = List::new(self.kinds.clone());
        let written = [&self.relationship, &self.jurisdiction, &self.activity];
        let paper = Paper {
            document_key,
            label: self.label.clone(),
            description: self.description.clone(),
            required: self.required,
            accepted_media_types: kinds.map_err(|code| Error::validation(None, code))?,
            max_files: self.max_files,
            when: conditions::read(prior, written.map(String::as_str))?,
        };
        paper.check().map_err(|rule| {
            let error = Error::from(rule);
            let kinds = error.field().is_some_and(|field| field == "accepted_media_types");
            if kinds { error.on("kinds[]") } else { error }
        })?;
        Ok(paper)
    }
}

async fn add(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    let reason = format!("Se agregó el documento «{}».", form.label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        let taken: Vec<_> =
            content.documents.iter().map(|item| item.document_key.clone()).collect();
        let paper = form.paper(Slug::from_label(&form.label, &taken), &[])?;
        content.documents.try_push(paper).map_err(|_| {
            Error::invalid("LIST_TOO_LONG", "Un formulario admite hasta 20 documentos.")
        })
    })?;
    let next = if form.another { "documentos" } else { "#documentos" };
    Ok(redirect_with(href(&id, next), "Documento agregado al borrador"))
}

async fn save(
    caller: Caller,
    Path((id, paper)): Path<(String, String)>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    let reason = format!("Cambió el documento «{}».", form.label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        let at = find(content, &paper)?;
        let place = &mut content.documents.as_mut_slice()[at];
        *place = form.paper(place.document_key.clone(), &place.when)?;
        Ok(())
    })?;
    Ok(redirect_with(href(&id, &anchor(&paper)), "Documento guardado en el borrador"))
}

async fn reorder(
    caller: Caller,
    Path((id, paper)): Path<(String, String)>,
    Form(key, form): Form<Move>,
) -> Out<Response> {
    change(&caller, (&id, form.version), &key, "Cambió el orden de los documentos.", |content| {
        let at = find(content, &paper)?;
        form.apply(content.documents.as_mut_slice(), at);
        Ok(())
    })?;
    Ok(redirect_with(href(&id, &anchor(&paper)), "Orden guardado en el borrador"))
}

async fn remove(
    caller: Caller,
    Path((id, paper)): Path<(String, String)>,
    Form(key, form): Form<Version>,
) -> Out<Response> {
    let content = caller.read(|tx| crate::template::get(tx, &id, Some(form.version), false))?;
    let content = content.content;
    let reason =
        format!("Se quitó el documento «{}».", content.documents[find(&content, &paper)?].label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        content.documents.retain(|item| *item.document_key != *paper);
        Ok(())
    })?;
    Ok(redirect_with(href(&id, "#documentos"), "Documento quitado del borrador"))
}
