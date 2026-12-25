//! One file: its words page by page, what was noted from it and what can be done with it.

use serde::Deserialize;
use traza_cases::{Cases, ui::Sheet};
use traza_db::{Names, Tx};
use traza_kit::{Error, Identifier, Result, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html,
    ui::{self, Item, Tone},
};

use super::{
    back, danger_form,
    documents::ours,
    href, inside,
    note::{Draft, Noted, marked},
    words,
};
use crate::{
    Records,
    api::documents as api,
    chain::Chained,
    document::{self, Document, DocumentView, PageText, Quarantine, Reading, Reason},
    extraction::{self, ExtractionView},
    intake::{self, Delete, Rescan, unscanned},
    proof::{self, ProofState},
    request::{self, Request},
    work,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/documentos/{document}", one)
        .form("/cases/{case}/documentos/{document}", note)
        .page("/cases/{case}/documentos/{document}/archivo", download)
        .form("/cases/{case}/documentos/{document}/revision", rescan)
        .form("/cases/{case}/documentos/{document}/eliminacion", remove)
}

/// A file of this case, with the request it answered. What the other company has not handed in
/// yet is still theirs, so nobody else sees it.
pub(super) fn find(tx: &Tx, case: &str, id: &str) -> Result<(DocumentView, Option<Request>)> {
    let view = document::get(tx, id, None)?;
    if *view.document.case_id != *case {
        return Err(Document::missing());
    }
    if !ours(tx, &view.document)? {
        return Err(if view.document.quarantine.removed() {
            Document::missing()
        } else {
            Error::missing(
                "DOCUMENT_NOT_SUBMITTED",
                "La otra empresa subió este archivo, pero todavía no ha enviado su respuesta. Lo verás cuando la envíe.",
            )
        });
    }
    let request = match &view.document.request_id {
        Some(id) => Some(request::get(tx, id, None)?.request),
        None => None,
    };
    Ok((view, request))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Place {
    pagina: Option<u32>,
    corregir: Option<Identifier>,
}
unchecked!(Place);

/// Everything the page of one file shows.
struct Opened {
    sheet: Sheet,
    view: DocumentView,
    request: Option<Request>,
    /// The words in view, when Traza could read them.
    page: Option<PageText>,
    /// Values noted in the whole case. The form suggests their names.
    values: Vec<ExtractionView>,
    correcting: Option<ExtractionView>,
    history: Vec<Document>,
    /// Checks of the policy this file answers today.
    supports: Vec<String>,
    /// Why it cannot be removed, if it cannot.
    kept: Option<Error>,
    antivirus: bool,
}

fn open(caller: &Caller, tx: &Tx, case: &str, id: &str, place: &Place) -> Result<Opened> {
    let sheet = Sheet::open(tx, case, caller.get::<Cases>())?;
    let (view, request) = find(tx, case, id)?;
    let document = &view.document;
    let readable = document.quarantine == Quarantine::Clean
        && document.extraction.status == Reading::Completed;
    let page = readable.then(|| document::page(tx, id, place.pagina.unwrap_or(1))).transpose()?;
    let correcting = match &place.corregir {
        Some(value) => Some(extraction::get(tx, value, None)?)
            .filter(|value| value.extraction.document_id == document.document_id),
        None => None,
    };
    let rules = proof::asked(&sheet.work)?;
    let mut supports = Vec::new();
    for proof in proof::of_case(tx, case)? {
        let rule = rules.iter().find(|rule| rule.check_id == proof.check_id);
        if let Some(rule) = rule
            && proof.document_id == document.document_id
            && proof.state == ProofState::Accepted
            && proof.current(rule)?
        {
            supports.push(rule.label.to_string());
        }
    }
    Ok(Opened {
        values: extraction::of_case(tx, case)?,
        history: document::history(tx, id, None, 50)?.items,
        kept: intake::removable(tx, document).err(),
        antivirus: caller.get::<Records>().antivirus.is_some(),
        sheet,
        view,
        request,
        page,
        correcting,
        supports,
    })
}

impl Opened {
    fn document(&self) -> &Document {
        &self.view.document
    }

    /// Whether the file can be downloaded and quoted.
    fn usable(&self) -> bool {
        self.document().quarantine == Quarantine::Clean
            && !(self.antivirus && unscanned(self.document()))
    }

    fn href(&self, path: &str) -> String {
        let document = self.document();
        href(&document.case_id, &format!("{}{path}", document.document_id))
    }

    /// Values read from this file, in reading order.
    fn noted(&self) -> impl Iterator<Item = &ExtractionView> {
        let id = &self.document().document_id;
        self.values.iter().filter(move |view| view.extraction.document_id == *id)
    }

    fn draft(&self) -> Html {
        let document = self.document();
        let text = self.page.as_ref().and_then(|page| page.text.as_deref());
        let prior = self.correcting.as_ref();
        let page = match &self.page {
            Some(page) => Some(page.page_number),
            None => document.media_type.image().then_some(1),
        };
        let fields = self.request.as_ref().map(|request| &*request.requirements.fields);
        let draft = Draft {
            document,
            page,
            copied: text.is_some_and(|text| !text.trim().is_empty()),
            asked: fields.unwrap_or_default(),
            used: &self.values,
            prior,
        };
        let action = match prior {
            Some(prior) => {
                let id = &prior.extraction.extraction_id;
                href(&document.case_id, &format!("valores/{id}/correccion"))
            }
            None => self.href(""),
        };
        draft.form(&action)
    }
}

async fn one(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Query(place): Query<Place>,
) -> Out<Page> {
    let opened = caller.read(|tx| open(&caller, tx, &case, &id, &place))?;
    let document = opened.document();
    let writes = opened.usable() && caller.can("case:write");
    // A sentence is noted over the page being read. Without text there is nothing to cover.
    let over = writes && opened.page.is_some() && opened.correcting.is_none();
    let removes = caller.can("case:lifecycle") && !document.quarantine.removed();
    let actions = html! {
        @if over { (ui::button_dialog("anotar", "Anotar un dato", "main")) }
        @if opened.usable() { a.btn href=(opened.href("/archivo")) download { "Descargar" } }
        @if removes { (ui::button_dialog("eliminar", "Eliminar documento", if opened.usable() { "quiet" } else { "" })) }
    };
    let page = inside(&opened.sheet, opened.view.title()).lead(brought(&opened)).actions(actions);
    let body = html! {
        div.split {
            div.stack { (standing(&opened, &caller)) (words_of(&opened)) }
            aside.stack {
                @if writes && !over {
                    section id="anotar" {
                        h2 { @if opened.correcting.is_some() { "Corregir este dato" } @else { "Anotar un dato" } }
                        (opened.draft())
                    }
                }
                (noted(&opened))
                (details(&opened))
            }
        }
        @if over { (ui::dialog("anotar", "Anotar un dato", opened.draft())) }
        @if removes { (ui::dialog("eliminar", "Eliminar este documento", farewell(&opened))) }
    };
    Ok(page.body(body).script("documentos.js"))
}

/// Who brought it and to answer what.
fn brought(opened: &Opened) -> Html {
    let document = opened.document();
    let day = time::date(document.uploaded_at.local_date());
    let Some(request) = &opened.request else {
        let who = opened.sheet.names.of(&document.uploaded_by);
        return html! { (words::size(document)) ". Lo subió " (who) " el " (day) "." };
    };
    let mut papers = request.requirements.documents.iter();
    let paper = papers.find(|paper| Some(&paper.document_key) == document.requirement_key.as_ref());
    let path = format!("solicitudes/{}", request.request_id);
    html! {
        (words::size(document)) ". "
        (request.recipient.organization) " lo entregó "
        @if let Some(paper) = paper { "como " (paper.label) " " }
        "en el formulario " a href=(href(&document.case_id, &path)) { (request.template_name) } "."
    }
}

/// What Traza is doing with the file, or what a person has to do about it.
fn standing(opened: &Opened, caller: &Caller) -> Html {
    let document = opened.document();
    if words::working(document, opened.antivirus) {
        let (title, body) = match document.quarantine {
            Quarantine::DeletionPending => (
                "Eliminando el archivo",
                "Su nombre, su texto y los datos anotados ya se borraron. Falta borrar el archivo guardado.",
            ),
            Quarantine::Clean if opened.usable() => (
                "Leyendo el texto",
                "Ya puedes descargarlo. Cuando termine, podrás seleccionar aquí la frase que importa.",
            ),
            Quarantine::Clean => (
                "Esperando el antivirus",
                "Este archivo llegó antes de que hubiera antivirus. Podrás abrirlo cuando termine de revisarlo.",
            ),
            _ => (
                "Revisando el archivo",
                "Traza comprueba que sea lo que dice ser antes de dejarlo abrir. Toma unos segundos.",
            ),
        };
        return html! { div id="trabajando" data-poll="1500" { (ui::note(Tone::Info, title, body)) } };
    }
    let reason = words::reason(&document.extraction.reason_code);
    match (document.quarantine, document.extraction.status) {
        (Quarantine::Infected, _) => ui::note(
            Tone::Bad,
            "Este archivo trae un programa dañino",
            "Nadie puede abrirlo. Elimínalo y pídele otra copia a quien lo envió.",
        ),
        (Quarantine::ScanUnavailable, _) => unchecked_file(opened, caller),
        (Quarantine::Deleted, _) => removed(document, &opened.sheet.names),
        (_, Reading::NoTextLayer) => ui::note(
            Tone::Info,
            "Este documento no trae texto",
            "Parece una copia escaneada. Descárgalo, mira lo que dice y escribe a mano la frase y el dato.",
        ),
        (_, Reading::Failed) => ui::note(Tone::Warn, "Traza no pudo leer el texto", reason),
        _ => html! {},
    }
}

fn unchecked_file(opened: &Opened, caller: &Caller) -> Html {
    let document = opened.document();
    let code = document.scan.as_ref().map_or("", |scan| scan.reason_code.as_str());
    ui::note(
        Tone::Warn,
        "Este archivo está sin revisar",
        html! {
            p { (words::reason(code)) }
            @if caller.can("case:write") {
                (ui::form(&opened.href("/revision"), html! {
                    (ui::hidden("version", document.revision))
                    div.row { button.btn.small type="submit" { "Revisarlo otra vez" } }
                }))
            }
        },
    )
}

/// The record that outlives a file.
fn removed(document: &Document, names: &Names) -> Html {
    let Some(deletion) = &document.deletion else { return html! {} };
    let erased = deletion.object_deleted_at.map(time::moment);
    html! {
        section {
            h2 { "Qué quedó de este documento" }
            p { "El archivo, su nombre, su texto y los datos anotados en él ya no existen en Traza. Este registro se conserva." }
            (ui::facts_lines([
                ("Lo eliminó", html! { (words::person(names, &deletion.requested_by)) ", " (time::moment(deletion.requested_at)) }),
                ("Por qué", html! { (deletion.reason) }),
                ("Archivo borrado", html! { (erased.as_deref().unwrap_or("Pendiente")) }),
            ]))
            @if let Some(plan) = &deletion.retention {
                p.muted { "Se eliminó porque terminó el plazo para conservarlo, el " (time::date(plan.retain_until.local_date())) "." }
            }
        }
    }
}

/// The page in view with its noted values marked, or the image.
fn words_of(opened: &Opened) -> Html {
    let document = opened.document();
    if document.media_type.image() && opened.usable() {
        let alt = format!("Imagen de {}", opened.view.title());
        return html! { img src=(opened.href("/archivo")) alt=(alt); };
    }
    let Some(page) = &opened.page else { return html! {} };
    let text = page.text.as_deref().unwrap_or_default();
    let (number, count) = (page.page_number, page.page_count);
    let values: Vec<_> = opened.noted().cloned().collect();
    let pager = ui::pager_for(number as usize, count as usize);
    html! {
        section id="texto" aria-label={ "Texto de la página " (number) } {
            (pager)
            @if text.trim().is_empty() {
                p.muted { "Esta página no trae texto. Puede ser una imagen escaneada; descarga el archivo para verla." }
            } @else {
                div.words data-texto { (marked(text, &values, number, &document.case_id)) }
            }
            @if page.truncated {
                p.muted { "Esta página es muy larga y aquí solo está el comienzo. Descarga el archivo para verla completa." }
            }
            (pager)
            @if count > 1 && document.media_type != crate::inspect::Media::Pdf {
                p.muted { "Traza divide este archivo en páginas para mostrarlo. Pueden no coincidir con las que ves en otro programa." }
            }
        }
    }
}

fn noted(opened: &Opened) -> Html {
    let case = &opened.document().case_id;
    let mut values = opened.noted().peekable();
    if values.peek().is_none() {
        return html! {
            @if opened.page.is_some() && opened.usable() {
                section {
                    h2 { "Datos anotados" }
                    p.muted { "Selecciona en la página la frase que importa y anota lo que dice. Queda con su lugar exacto, y otra persona la revisa." }
                }
            }
        };
    }
    let entry = |view: &ExtractionView| {
        let item = &view.extraction;
        let value = view.value.as_deref().unwrap_or("Dato eliminado");
        Item::new(href(case, &format!("valores/{}", item.extraction_id)), value)
            .body(html! { (item.label) })
            .meta(format!("Página {}", item.locator.page_number))
            .meta(words::noted(view))
    };
    html! { section { h2 { "Datos anotados" } (ui::items(values.map(entry))) } }
}

fn details(opened: &Opened) -> Html {
    let document = opened.document();
    let checked = match &document.scan {
        Some(_) if unscanned(document) => "Se comprobó su formato, sin antivirus".into(),
        Some(scan) if document.quarantine == Quarantine::Clean => {
            format!("Sin virus, según {}, {}", scan.engine, time::moment(scan.scanned_at))
        }
        _ => document.quarantine.label().to_owned(),
    };
    let pages = document.extraction.page_count.map(|count| fmt::count(count, "página", "páginas"));
    html! {
        section {
            h2 { "Sobre este archivo" }
            (ui::facts([
                ("De dónde salió", html! { (document.provenance.label()) }),
                ("Recibido", html! { (time::moment(document.uploaded_at)) }),
                ("Revisión del archivo", html! { (checked) }),
            ]))
            @if let Some(pages) = pages { p.muted { "Traza leyó " (pages) "." } }
            @if !opened.supports.is_empty() {
                p { "Responde a lo que pide la política en " (opened.supports.join(", ")) "." }
            }
            (ui::more("Historial y huella", html! {
                div.stack {
                    (past(opened))
                    p.muted { "Huella del archivo, para comprobar que nadie lo cambió." }
                    code style="overflow-wrap:anywhere" { (document.object.sha256) }
                }
            }))
        }
    }
}

fn past(opened: &Opened) -> Html {
    let history = &opened.history;
    let entries: Vec<_> = history
        .iter()
        .enumerate()
        .filter_map(|(index, version)| {
            let said = step(version, history.get(index + 1), &opened.sheet.names)?;
            Some((version.updated_at, html! { (said) }, None))
        })
        .collect();
    ui::history(&entries)
}

/// What a version changed. Steps that mean nothing to a person say nothing.
fn step(version: &Document, prior: Option<&Document>, names: &Names) -> Option<String> {
    let who = words::person(names, &version.updated_by);
    let Some(prior) = prior else { return Some(format!("Lo subió {who}")) };
    let checked = if unscanned(version) {
        "Se comprobó que es lo que dice ser, sin antivirus"
    } else {
        "El antivirus no encontró nada"
    };
    if version.quarantine == prior.quarantine {
        let said = match version.extraction.status {
            _ if version.scan != prior.scan => checked,
            Reading::Completed => "Traza leyó su texto",
            Reading::NoTextLayer => "Traza vio que no trae texto",
            Reading::Failed => "Traza no pudo leer su texto",
            _ => return None,
        };
        return Some(said.into());
    }
    match version.quarantine {
        Quarantine::Received => Some(format!("Lo mandó a revisar otra vez {who}")),
        Quarantine::Scanning => None,
        Quarantine::Clean => Some(checked.into()),
        Quarantine::Infected => Some("El antivirus encontró un programa dañino".into()),
        Quarantine::ScanUnavailable => Some("No se pudo revisar".into()),
        Quarantine::DeletionPending => Some(format!("Lo eliminó {who}")),
        Quarantine::Deleted => Some("Se borró el archivo guardado".into()),
    }
}

/// What goes away with the file, before anyone removes it.
fn farewell(opened: &Opened) -> Html {
    let document = opened.document();
    if let Some(why) = &opened.kept {
        let path = format!("/lifecycle/documentos/{}", document.document_id);
        return html! {
            div.stack.tight {
                p { (why.message()) }
                @if why.is("DOCUMENT_SUBMITTED") {
                    div.row { (ui::btn(&path, "Ver cuándo se puede eliminar")) }
                }
            }
        };
    }
    let noted = opened.noted().count() as i64;
    danger_form(
        &opened.href("/eliminacion"),
        "Eliminar para siempre",
        html! {
            (ui::hidden("version", document.revision))
            div.stack.tight {
                p {
                    "Se borran el archivo, su nombre y su texto"
                    @if noted > 0 { ", y " (fmt::count(noted, "dato anotado", "datos anotados")) }
                    ". No se puede deshacer."
                }
                @if !opened.supports.is_empty() {
                    p { "La política se quedará sin soporte en " (opened.supports.join(", ")) "." }
                }
                p.muted { "Queda registrado quién lo eliminó, cuándo y por qué. Las copias que alguien ya descargó y las copias de seguridad no se borran desde aquí." }
            }
            (ui::textarea("reason", "Por qué lo eliminas").max(2000).hint("Al menos 10 caracteres. No repitas lo que decía el documento."))
        },
    )
}

async fn note(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Noted>,
) -> Out<Response> {
    let id = traza_cases::ident(&id)?;
    let saved = caller.write(|tx| {
        find(tx, &case, &id)?;
        extraction::record(tx, &form.record(tx, &id)?, &key)
    })?;
    let item = &saved.extraction;
    let place = format!("{id}?pagina={}#dato-{}", item.locator.page_number, item.extraction_id);
    Ok(back(&case, &place, "Dato guardado. Falta que otra persona lo revise."))
}

async fn download(caller: Caller, Path((case, id)): Path<(String, String)>) -> Out<Response> {
    caller.read(|tx| find(tx, &case, &id))?;
    Ok(api::download(&caller, &id).await?)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Again {
    version: i64,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Removal {
    version: i64,
    reason: Reason,
}
unchecked!(Again, Removal);

async fn rescan(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Again>,
) -> Out<Response> {
    let view = caller.write(|tx| {
        find(tx, &case, &id)?;
        intake::rescan(tx, &id, &Rescan { expected_revision: form.version }, &key)
    })?;
    work::soon(&caller.app, &view.document.tenant_id, &id);
    Ok(back(&case, &id, "Traza está revisando el archivo otra vez"))
}

async fn remove(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Removal>,
) -> Out<Response> {
    let (view, _) = caller.read(|tx| find(tx, &case, &id))?;
    let body = Delete {
        expected_revision: form.version,
        reason: form.reason,
        confirm_document_id: view.document.document_id,
    };
    api::remove(&caller, &id, &body, &key).await?;
    let message = view.display_name.map(|name| format!("{name} se eliminó"));
    Ok(back(&case, "", message.as_deref().unwrap_or("Documento eliminado")))
}
