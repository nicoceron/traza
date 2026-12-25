//! The questions of a form: the list, adding, changing, ordering and dropping them.

use serde::Deserialize;
use traza_kit::{Check, Error, List, Result, Str, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options, redirect_with, ui,
};

use super::{
    conditions::{self, Known},
    order::{Move, buttons},
    template::{Version, change, editable, gone, href, part, when},
};
use crate::{
    extraction::Label,
    slug::Slug,
    template::{AnswerKind, Condition, Content, Question, Template},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/kyb-templates/{form}/preguntas", new)
        .form("/kyb-templates/{form}/preguntas", add)
        .page("/kyb-templates/{form}/preguntas/{field}", one)
        .form("/kyb-templates/{form}/preguntas/{field}", save)
        .form("/kyb-templates/{form}/preguntas/{field}/orden", reorder)
        .form("/kyb-templates/{form}/preguntas/{field}/retiro", remove)
}

pub(super) fn section(form: &Template, edits: bool) -> Html {
    let fields = &form.content.fields;
    let path = |rest: &str| href(&form.template_id, &format!("preguntas{rest}"));
    html! {
        section id="preguntas" {
            div.row.between {
                h2 { "Preguntas" }
                @if edits { (ui::small_btn(&path(""), "Agregar una pregunta")) }
            }
            @if fields.is_empty() {
                p.muted { "Este formulario no hace preguntas." }
            } @else {
                ul.items {
                    @for (at, field) in fields.iter().enumerate() {
                        @let own = path(&format!("/{}", field.field_id));
                        li id={ "pregunta-" (field.field_id) } {
                            div {
                                h3 { @if edits { a href=(own) { (field.label) } } @else { (field.label) } }
                                @if !field.help.is_empty() { p { (field.help) } }
                                div.meta {
                                    span { (field.kind.label()) }
                                    span { @if field.required { "Obligatoria" } @else { "Opcional" } }
                                    (when(&field.when))
                                }
                            }
                            @if edits {
                                div.aside { (buttons(&format!("{own}/orden"), form.revision, &field.label, (at, fields.len()))) }
                            }
                        }
                    }
                }
            }
        }
    }
}

/// Where a question is in the page of its form.
fn anchor(field: &str) -> String {
    format!("#pregunta-{field}")
}

/// Answers a person types, so their length matters.
const TYPED: [AnswerKind; 4] =
    [AnswerKind::Text, AnswerKind::LongText, AnswerKind::Number, AnswerKind::Identifier];

fn editor(form: &Template, field: Option<&Question>, known: &Known) -> Html {
    let path = field.map_or_else(|| "preguntas".into(), |f| format!("preguntas/{}", f.field_id));
    let lines: Vec<_> = field.iter().flat_map(|f| &f.choices).map(|c| c.as_str()).collect();
    let required = field.is_none_or(|field| field.required);
    let rules = field.map_or(&[][..], |field| &field.when);
    ui::form(
        &href(&form.template_id, &path),
        html! {
            (ui::hidden("version", form.revision))
            (ui::text("label", "Pregunta").maybe(field.map(|f| &f.label)).max(200))
            (ui::text("help", "Ayuda para responderla").maybe(field.map(|f| &f.help)).max(500).optional()
                .hint("Aparece debajo de la pregunta."))
            (ui::select("kind", "Cómo se responde", options!(AnswerKind))
                .value(field.map_or(AnswerKind::Text, |f| f.kind)))
            (ui::when("kind", &[AnswerKind::Choice.as_str()],
                ui::textarea("choices", "Opciones de la lista").value(lines.join("\n")).sometimes()
                    .hint("Una por línea. Solo cuentan si se responde con una opción de una lista.")))
            (ui::when("kind", &TYPED.map(AnswerKind::as_str),
                ui::more("Largo de la respuesta", ui::number("max_length", "Máximo de caracteres")
                    .value(field.map_or(500, |f| f.max_length)).between(Some(1), Some(4000)))))
            (ui::check("required", "Es obligatorio responderla", required, None))
            (conditions::editor(rules, known))
            div.row {
                button.btn.main type="submit" { @if field.is_some() { "Guardar pregunta" } @else { "Agregar pregunta" } }
                @if field.is_none() {
                    button.btn type="submit" name="another" value="true" { "Agregarla y escribir otra" }
                }
            }
        },
    )
}

async fn new(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (form, known) = editable(&caller, &id)?;
    Ok(part(&form, "Agregar una pregunta").body(editor(&form, None, &known)))
}

fn find(content: &Content, key: &str) -> Result<usize> {
    content.fields.iter().position(|field| *field.field_id == *key).ok_or_else(gone)
}

async fn one(caller: Caller, Path((id, key)): Path<(String, String)>) -> Out<Page> {
    let (form, known) = editable(&caller, &id)?;
    let field = &form.content.fields[find(&form.content, &key)?];
    let drop = ui::form(
        &href(&id, &format!("preguntas/{key}/retiro")),
        html! {
            (ui::hidden("version", form.revision))
            p.muted { "Quitarla solo cambia el borrador. Las solicitudes ya enviadas la conservan." }
            div.row { button.btn.danger type="submit" { "Quitar esta pregunta" } }
        },
    );
    Ok(part(&form, &*field.label).body(html! {
        (editor(&form, Some(field), &known))
        (drop)
    }))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Written {
    version: i64,
    label: Label,
    #[serde(default)]
    help: Str<0, 500>,
    kind: AnswerKind,
    #[serde(default)]
    choices: String,
    #[serde(default)]
    required: bool,
    max_length: usize,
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
    fn question(&self, field_id: Slug, prior: &[Condition]) -> Result<Question> {
        let wrong =
            |code| Error::refused(Some("choices".into()), "REQUEST_VALIDATION_FAILED", code);
        let lines = self.choices.lines().map(str::trim).filter(|line| !line.is_empty());
        let choices: Vec<_> = match self.kind {
            AnswerKind::Choice => lines.map(Str::new).collect::<Result<_, _>>().map_err(wrong)?,
            _ => Vec::new(),
        };
        // Nobody chooses the length of a date or of an option, so it never gets in the way.
        let longest = choices.iter().map(|choice: &Str<1, 200>| choice.chars().count()).max();
        let max_length = match self.kind {
            AnswerKind::Choice => self.max_length.max(longest.unwrap_or_default()),
            AnswerKind::Date => self.max_length.max(10),
            _ => self.max_length,
        };
        let written = [&self.relationship, &self.jurisdiction, &self.activity];
        let question = Question {
            field_id,
            label: self.label.clone(),
            help: self.help.clone(),
            kind: self.kind,
            required: self.required,
            choices: List::new(choices).map_err(wrong)?,
            max_length,
            when: conditions::read(prior, written.map(String::as_str))?,
        };
        question.check()?;
        Ok(question)
    }
}

async fn add(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    let reason = format!("Se agregó la pregunta «{}».", form.label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        let taken: Vec<_> = content.fields.iter().map(|field| field.field_id.clone()).collect();
        let question = form.question(Slug::from_label(&form.label, &taken), &[])?;
        content.fields.try_push(question).map_err(|_| {
            Error::invalid("LIST_TOO_LONG", "Un formulario admite hasta 40 preguntas.")
        })
    })?;
    let next = if form.another { "preguntas" } else { "#preguntas" };
    Ok(redirect_with(href(&id, next), "Pregunta agregada al borrador"))
}

async fn save(
    caller: Caller,
    Path((id, field)): Path<(String, String)>,
    Form(key, form): Form<Written>,
) -> Out<Response> {
    let reason = format!("Cambió la pregunta «{}».", form.label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        let at = find(content, &field)?;
        let place = &mut content.fields.as_mut_slice()[at];
        *place = form.question(place.field_id.clone(), &place.when)?;
        Ok(())
    })?;
    Ok(redirect_with(href(&id, &anchor(&field)), "Pregunta guardada en el borrador"))
}

async fn reorder(
    caller: Caller,
    Path((id, field)): Path<(String, String)>,
    Form(key, form): Form<Move>,
) -> Out<Response> {
    change(&caller, (&id, form.version), &key, "Cambió el orden de las preguntas.", |content| {
        let at = find(content, &field)?;
        form.apply(content.fields.as_mut_slice(), at);
        Ok(())
    })?;
    Ok(redirect_with(href(&id, &anchor(&field)), "Orden guardado en el borrador"))
}

async fn remove(
    caller: Caller,
    Path((id, field)): Path<(String, String)>,
    Form(key, form): Form<Version>,
) -> Out<Response> {
    let content = caller.read(|tx| crate::template::get(tx, &id, Some(form.version), false))?;
    let content = content.content;
    let reason =
        format!("Se quitó la pregunta «{}».", content.fields[find(&content, &field)?].label);
    change(&caller, (&id, form.version), &key, &reason, |content| {
        content.fields.retain(|item| *item.field_id != *field);
        Ok(())
    })?;
    Ok(redirect_with(href(&id, "#preguntas"), "Pregunta quitada del borrador"))
}
