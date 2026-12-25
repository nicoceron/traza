//! The forms a workspace asks others to fill in: the list, and starting a new one.

use serde::Deserialize;
use traza_kit::{Check, List, Result, Str, fmt, text::excerpt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Query, Response, Routes, html, redirect_with,
    ui::{self, Choice, Item, Mark, Section},
};

use super::requests::size;
use crate::{
    inspect::Media,
    slug::Slug,
    template::{self, AnswerKind, Content, Paper, Question, Template, TemplateStatus},
};

pub(super) const ROOT: &str = "/kyb-templates";

pub(super) fn routes() -> Routes {
    Routes::new().page(ROOT, list).page("/kyb-templates/nuevo", new).form(ROOT, create)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Paged {
    #[serde(default)]
    cursor: Str<0, 160>,
}
unchecked!(Paged);

async fn list(caller: Caller, Query(paged): Query<Paged>) -> Out<Page> {
    let manages = caller.can("kyb:template");
    let (page, live, names) = caller.read(|tx| {
        let page = template::list(tx, !manages, &paged.cursor, 25)?;
        // Forms that can be sent today, also while someone prepares their next version.
        let mut live = Vec::new();
        for form in &page.items {
            match template::get(tx, &form.template_id, None, true) {
                Ok(_) => live.push(form.template_id.clone()),
                Err(error) if error.status() == 404 => {}
                Err(error) => return Err(error),
            }
        }
        Ok((page, live, tx.names()?))
    })?;
    let entry = |form: &Template| {
        Item::new(format!("{ROOT}/{}", form.template_id), &*form.content.name)
            .body(excerpt(&form.content.purpose_notice, 180))
            .meta(size(&form.content))
            .meta(format!("{}, {}", names.of(&form.updated_by), time::moment(form.updated_at)))
            .aside(standing(form.status, live.contains(&form.template_id)))
    };
    let body = html! {
        @if page.items.is_empty() {
            (none(manages))
        } @else {
            h2.sr { (fmt::count(page.items.len() as i64, "formulario", "formularios")) }
            (ui::items(page.items.iter().map(entry)))
            (ui::pager(page.next_cursor.as_deref()))
            @if caller.can("kyb:request") {
                p.muted {
                    "Un formulario publicado se envía desde un caso, en la pestaña Documentos. "
                    a href="/cases" { "Ver los casos" }
                }
            }
        }
    };
    // Without any form the page itself offers to create the first one.
    let create = manages && !page.items.is_empty();
    Ok(Page::new("Formularios para otras empresas", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .lead("Lo que tu equipo pregunta y pide a un proveedor o a un cliente antes de trabajar con él.")
        .actions(html! { @if create { (ui::main_btn("/kyb-templates/nuevo", "Crear un formulario")) } })
        .body(body))
}

/// Whether a form can be sent, and whether something in it is still unpublished.
pub(super) fn standing(newest: TemplateStatus, live: bool) -> Html {
    match (newest, live) {
        (TemplateStatus::Published, _) => ui::mark(Mark::Full, "Publicado"),
        (TemplateStatus::Draft, true) => {
            ui::mark(Mark::Half, "Publicado, con cambios sin publicar")
        }
        (TemplateStatus::Draft, false) => ui::mark(Mark::Open, "Borrador"),
    }
}

fn none(manages: bool) -> Html {
    ui::empty(
        "Todavía no hay formularios",
        if manages {
            "Un formulario reúne las preguntas y los documentos que siempre pides. Se crea una vez y sirve para todos los casos."
        } else {
            "Quien administra el espacio puede crear uno. Cuando lo publique lo verás aquí."
        },
        html! { @if manages { (ui::btn("/kyb-templates/nuevo", "Crear un formulario")) } },
    )
}

/// What most companies ask of a new supplier, with the help the other company reads.
const QUESTIONS: [(&str, AnswerKind, &str); 7] = [
    ("Razón social", AnswerKind::Text, "Como aparece en el certificado de la cámara de comercio."),
    ("NIT", AnswerKind::Identifier, "Con el dígito de verificación."),
    ("Dirección y ciudad", AnswerKind::Text, ""),
    ("Representante legal", AnswerKind::Text, "Nombre completo."),
    ("Correo para facturación electrónica", AnswerKind::Text, ""),
    ("Actividad principal", AnswerKind::LongText, "Qué vende o qué servicio presta la empresa."),
    (
        "¿La empresa o sus representantes tienen sanciones vigentes?",
        AnswerKind::Choice,
        "Sanciones de una entidad pública, en Colombia o en otro país.",
    ),
];

const PAPERS: [(&str, &str); 5] = [
    (
        "Certificado de existencia y representación legal",
        "De la cámara de comercio, expedido hace menos de 30 días.",
    ),
    ("RUT", "El que está vigente en la DIAN."),
    ("Certificación bancaria", "De la cuenta donde recibirán los pagos."),
    ("Estados financieros", "Los del último año cerrado, firmados."),
    ("Documento de identidad del representante legal", "Por los dos lados."),
];

/// How many of each list come already chosen.
const USUAL: usize = 4;
const USUAL_PAPERS: usize = 2;

const PURPOSE: &str = "Usaremos esta información para comprobar los datos de tu empresa y decidir si podemos trabajar juntos. No la usaremos para nada más.";
const RETENTION: &str = "La guardaremos mientras dure la relación comercial y durante el tiempo que la ley exija después. Puedes pedirnos en cualquier momento que corrijamos o eliminemos tus datos.";
const ATTESTATION: &str = "Declaro que la información y los documentos entregados son veraces, completos y corresponden a la organización que represento.";

async fn new(caller: Caller) -> Out<Page> {
    caller.require("kyb:template")?;
    let choice = |at: usize, label: &'static str, help: &'static str| {
        let choice = Choice::new(at.to_string(), label);
        if help.is_empty() { choice } else { choice.hint(help) }
    };
    let questions: Vec<_> =
        (0..).zip(QUESTIONS).map(|(at, (label, _, help))| choice(at, label, help)).collect();
    let papers: Vec<_> =
        (0..).zip(PAPERS).map(|(at, (label, help))| choice(at, label, help)).collect();
    let first = ["0", "1", "2", "3", "4", "5", "6"];
    let form = ui::form(
        ROOT,
        html! {
            (ui::text("name", "Nombre del formulario").max(200).placeholder("Vinculación de proveedores")
                .hint("Lo leerá la empresa que lo responda."))
            (ui::multi("questions[]", "Qué vas a preguntar", &questions, &first[..USUAL]))
            (ui::multi("papers[]", "Qué documentos vas a pedir", &papers, &first[..USUAL_PAPERS]))
            (ui::check("owners", "Pedir también quiénes son los dueños de la empresa y con qué porcentaje", false, None))
            (notices(PURPOSE, RETENTION, ATTESTATION))
            (ui::submit("Crear borrador"))
        },
    );
    Ok(Page::new("Crear un formulario", Section::Settings)
        .crumb("/ajustes", "Ajustes")
        .crumb(ROOT, "Formularios")
        .lead("Empieza con lo más común. En el siguiente paso cambias cada pregunta, agregas otras y lo pruebas antes de publicarlo.")
        .body(form))
}

/// The three texts that the other company reads.
pub(super) fn notices(purpose: &str, retention: &str, attestation: &str) -> Html {
    html! {
        (ui::textarea("purpose_notice", "Para qué usarás la información").value(purpose).max(4000)
            .hint("La otra empresa lo lee antes de empezar. Muéstraselo a quien responde por los datos personales en tu empresa."))
        (ui::textarea("retention_notice", "Cuánto tiempo la guardarás").value(retention).max(2000))
        (ui::textarea("attestation_text", "Qué declara quien firma").value(attestation).max(2000))
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Start {
    name: Str<3, 200>,
    #[serde(default, rename = "questions[]")]
    questions: Vec<usize>,
    #[serde(default, rename = "papers[]")]
    papers: Vec<usize>,
    #[serde(default)]
    owners: bool,
    purpose_notice: Str<20, 4000>,
    retention_notice: Str<20, 2000>,
    attestation_text: Str<20, 2000>,
}
unchecked!(Start);

impl Start {
    fn content(self) -> Result<Content> {
        let mut keys = Vec::new();
        let mut key = |label: &str| {
            let key = Slug::from_label(label, &keys);
            keys.push(key.clone());
            key
        };
        let picked = self.questions.iter().filter_map(|at| QUESTIONS.get(*at));
        let fields = picked.map(|(label, kind, help)| Question {
            field_id: key(label),
            label: Str::clip(label),
            help: Str::clip(help),
            kind: *kind,
            required: true,
            choices: if *kind == AnswerKind::Choice { yes_or_no() } else { List::default() },
            max_length: if *kind == AnswerKind::LongText { 2000 } else { 300 },
            when: List::default(),
        });
        let fields = fields.collect();
        let picked = self.papers.iter().filter_map(|at| PAPERS.get(*at));
        let documents = picked.map(|(label, help)| Paper {
            document_key: key(label),
            label: Str::clip(label),
            description: Str::clip(help),
            required: true,
            accepted_media_types: usual_kinds(),
            max_files: 1,
            when: List::default(),
        });
        let content = Content {
            documents: List::new(documents.collect()).unwrap_or_default(),
            fields: List::new(fields).unwrap_or_default(),
            name: self.name,
            purpose_notice: self.purpose_notice,
            retention_notice: self.retention_notice,
            attestation_text: self.attestation_text,
            request_ownership: self.owners,
            request_validity_days: 14,
            valid_until: None,
            change_reason: Str::clip("Se creó el formulario."),
        };
        content.check()?;
        Ok(content)
    }
}

fn yes_or_no() -> List<Str<1, 200>, 30> {
    List::new(vec![Str::clip("No"), Str::clip("Sí")]).unwrap_or_default()
}

/// A paper usually arrives as a PDF or as a photo taken with a phone.
pub(super) fn usual_kinds() -> List<Media, 7> {
    List::new(vec![Media::Pdf, Media::Jpeg, Media::Png]).unwrap_or_default()
}

async fn create(caller: Caller, Form(key, form): Form<Start>) -> Out<Response> {
    let content = form.content()?;
    let made = caller.write(|tx| template::create(tx, &content, &key))?;
    Ok(redirect_with(
        format!("{ROOT}/{}", made.template_id),
        "Borrador creado. Revísalo y publícalo cuando esté listo.",
    ))
}
