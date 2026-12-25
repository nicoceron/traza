//! One request for help: what was said, how it stands and the next message.

use serde::Deserialize;
use traza_cases::Cases;
use traza_db::Tx;
use traza_kit::{Page as Slice, Result, Str, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Choice, Section, Tone},
};

use super::{address, called, day, failures, help::href, opened, own, words, written};
use crate::{
    acting::{Acting, within},
    failure::{self, Failed},
    support::{self, Inform, Request, Respond, State, Voice},
};

const MESSAGES: usize = 50;

pub(super) fn routes() -> Routes {
    const ONE: &str = "/support/solicitudes/{id}";
    Routes::new()
        .page(ONE, page)
        .form(&format!("{ONE}/respuesta"), respond)
        .form(&format!("{ONE}/informacion"), inform)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Earlier {
    /// Shows the messages before this one.
    cursor: Option<i64>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Answer {
    revision: i64,
    respuesta: Str<3, 4000>,
    estado: State,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct More {
    revision: i64,
    mensaje: Str<3, 4000>,
}
unchecked!(Earlier, Answer, More);

/// Who asked, for whoever answers.
struct Asker {
    name: String,
    email: Option<String>,
    outside: bool,
}

struct View {
    last: Request,
    messages: Slice<Request>,
    /// Who wrote each message, in the same order.
    authors: Vec<String>,
    failed: Option<Failed>,
    /// The title of its case, when the person who looks may open it.
    case: Option<String>,
    asker: Option<Asker>,
}

async fn page(caller: Caller, Path(id): Path<String>, Query(asked): Query<Earlier>) -> Out<Page> {
    let view = caller.read(|tx| view(tx, caller.get(), &id, asked.cursor))?;
    let last = &view.last;
    opened(&caller, &last.submitted_by, &last.updated_by, &id, last.revision);
    let list = if view.asker.is_some() { "Solicitudes de ayuda" } else { "Mis solicitudes" };
    Ok(Page::new(last.submission.summary.as_str(), Section::None)
        .crumb("/support", "Ayuda")
        .crumb("/support/solicitudes", list)
        .lead(lead(&view))
        .body(html! {
            div.split {
                div.stack {
                    section {
                        h2 { "Conversación" }
                        (messages(&view))
                        (ui::pager(view.messages.next_cursor.as_deref()))
                    }
                    (next(&view))
                }
                aside.stack { (about(&view)) }
            }
        }))
}

fn view(tx: &Tx, cases: &Cases, id: &str, before: Option<i64>) -> Result<View> {
    within(tx, &support::home(tx, id)?, |by| {
        let last = support::get(by, id, None)?;
        let messages = support::history(by, id, before, MESSAGES)?;
        let authors = messages.items.iter().map(|one| called(tx, &one.entry.author_id));
        let authors = authors.collect::<Result<_>>()?;
        let trace = last.submission.trace_id.as_deref();
        let failed = trace.map(|trace| failure::find(by, trace)).transpose()?.flatten();
        let outside = !own(tx, &last.tenant_id)?;
        let case = last.submission.case_id.as_deref().filter(|_| !outside);
        // The case may have been restricted after somebody asked about it.
        let case = case.and_then(|case| cases.get(tx, case, None).ok());
        let asker = if by.answers { Some(asker(by.tx, &last, outside)?) } else { None };
        let case = case.map(|work| work.title.to_string());
        Ok(View { last, messages, authors, failed, case, asker })
    })
}

fn asker(there: &Tx, request: &Request, outside: bool) -> Result<Asker> {
    let email = "SELECT email FROM identity_membership WHERE principal_id = ? AND tenant_id = ?";
    Ok(Asker {
        name: there.name_of(&request.submitted_by)?,
        email: there.value(email, (&request.submitted_by, there.tenant()?))?,
        outside,
    })
}

fn lead(view: &View) -> String {
    let who = view.asker.as_ref().map(|asker| asker.name.as_str());
    let when = time::date(view.last.updated_at.local_date());
    match (view.last.status, who) {
        (State::Open, None) if view.last.revision == 1 => "Todavía nadie la ha respondido.".into(),
        (State::Open, None) => "Tu último mensaje espera una respuesta.".into(),
        (State::Open, Some(_)) => format!("Espera una respuesta desde el {when}."),
        (State::Working, _) => "Alguien la está revisando.".into(),
        (State::Waiting, None) => "Falta un dato tuyo para seguir.".into(),
        (State::Waiting, Some(name)) => format!("Espera un dato de {name} desde el {when}."),
        (State::Resolved, _) => format!("Se resolvió el {when}."),
        (State::Closed, _) => format!("Se cerró el {when}."),
    }
}

/// The oldest message goes first, as in any conversation.
fn messages(view: &View) -> Html {
    let entries: Vec<_> = view
        .messages
        .items
        .iter()
        .zip(&view.authors)
        .rev()
        .map(|(one, author)| {
            let what = html! {
                strong { (author) }
                (written(&one.entry.message))
            };
            let left = (one.entry.kind == Voice::Answered).then(|| words::request(one.status));
            (one.updated_at, what, left)
        })
        .collect();
    ui::history(&entries)
}

fn next(view: &View) -> Html {
    let last = &view.last;
    let id = &last.request_id;
    let form = |what: &str, body: Html| {
        ui::form(
            &format!("{}/{what}", href(id)),
            html! { (ui::hidden("revision", last.revision)) (body) },
        )
    };
    if view.asker.is_some() {
        return html! {
            section {
                h2 { "Responder" }
                (form("respuesta", html! {
                    (ui::textarea("respuesta", "Tu respuesta").max(4000))
                    (ui::radios("estado", "Cómo queda la solicitud", &states(), ""))
                    (ui::submit("Enviar la respuesta"))
                }))
            }
        };
    }
    let (title, label, hint, button) = match last.status {
        State::Closed => {
            let again = address("/support/nueva", &[("caso", last.submission.case_id.as_deref())]);
            return html! {
                section {
                    p { "En una solicitud cerrada ya no se puede escribir." }
                    div.row { (ui::btn(&again, "Pedir ayuda de nuevo")) }
                }
            };
        }
        State::Waiting => ("Responder", "Tu respuesta", "", "Enviar la respuesta"),
        State::Resolved => (
            "Si sigue pasando",
            "Qué pasa ahora",
            "Al enviarlo, la solicitud se abre de nuevo.",
            "Abrir de nuevo",
        ),
        State::Open | State::Working => {
            ("Agregar algo", "Qué más hay que saber", "", "Agregar a la solicitud")
        }
    };
    html! {
        section {
            h2 { (title) }
            (form("informacion", html! {
                @let field = ui::textarea("mensaje", label).max(4000);
                @if hint.is_empty() { (field) } @else { (field.hint(hint)) }
                (ui::submit(button))
            }))
        }
    }
}

fn states() -> Vec<Choice> {
    let choice = |state: State, hint| Choice::new(state.as_str(), state.label()).hint(hint);
    vec![
        choice(State::Working, "Sigues trabajando en ella."),
        choice(State::Waiting, "La persona ve que falta un dato suyo."),
        choice(State::Resolved, "La persona puede abrirla de nuevo."),
        choice(State::Closed, "La persona ya no puede escribir en ella."),
    ]
}

fn about(view: &View) -> Html {
    let asked = &view.last.submission;
    let first = view.messages.items.iter().find(|one| one.revision == 1);
    let mut rows = vec![
        ("Estado", words::request(view.last.status)),
        ("Sobre qué es", html! { (asked.category.label()) }),
    ];
    if let Some(asker) = &view.asker {
        rows.push((
            "Quién la pidió",
            html! {
                (asker.name)
                @if let Some(email) = &asker.email { br; a href={ "mailto:" (email) } { (email) } }
                @if asker.outside { br; span.muted { "De otro espacio de trabajo" } }
            },
        ));
    }
    if let Some(first) = first {
        rows.push(("Cuándo se pidió", day(first.updated_at)));
    }
    if let Some(failed) = &view.failed {
        rows.push((
            "Qué falló",
            html! {
                (words::failed(failed)) br;
                span.muted { (words::reason(failed)) ", " (time::moment(failed.occurred_at)) }
            },
        ));
    }
    if let (Some(case), Some(title)) = (&asked.case_id, &view.case) {
        rows.push(("Caso", html! { a href=(traza_cases::ui::href(case, "")) { (title) } }));
        if let Some(report) = &asked.feedback_id {
            let report = traza_cases::ui::href(case, &format!("problemas/{report}"));
            rows.push(("Problema reportado", html! { a href=(report) { "Ver el reporte" } }));
        }
    }
    html! {
        section { h2 { "Sobre esta solicitud" } (ui::facts_lines(rows)) }
        @if view.asker.is_some() { (technical(view)) }
        @if view.asker.as_ref().is_some_and(|asker| asker.outside) && asked.case_id.is_some() {
            (ui::note(Tone::Info, "", "Es sobre un caso de otro espacio de trabajo, así que no lo puedes abrir. Si necesitas algo de él, pídelo en tu respuesta."))
        }
    }
}

/// What whoever answers needs to look for the failure in the records of the installation.
fn technical(view: &View) -> Html {
    let asked = &view.last.submission;
    let code = |text: &str| html! { code { (text) } };
    let mut rows = vec![
        ("Solicitud", code(&view.last.request_id)),
        ("Espacio de trabajo", code(&view.last.tenant_id)),
    ];
    if let Some(failed) = &view.failed {
        rows.extend(failures::technical(failed));
    } else if let Some(trace) = &asked.trace_id {
        rows.push(("Referencia", code(trace)));
        if view.last.trace_binding.as_ref().is_some_and(|known| known.record_kinds.is_empty()) {
            rows.push(("Registros", html! { "Ninguno con esa referencia" }));
        }
    }
    if let Some(case) = &view.last.case_binding {
        rows.push(("Caso", code(&case.case_id)));
        if let Some(revision) = case.revision {
            rows.push(("Versión del caso", html! { (revision) }));
        }
    }
    ui::more("Datos técnicos", ui::facts_lines(rows))
}

async fn respond(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Answer>,
) -> Out<Response> {
    let body =
        Respond { expected_revision: form.revision, status: form.estado, message: form.respuesta };
    caller.write(|tx| {
        within(tx, &support::home(tx, &id)?, |by| support::respond(by, &id, &body, &key))
    })?;
    Ok(redirect_with(href(&id), "Enviamos la respuesta"))
}

async fn inform(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<More>,
) -> Out<Response> {
    let body = Inform { expected_revision: form.revision, message: form.mensaje };
    caller.write(|tx| support::inform(&Acting::own(tx)?, &id, &body, &key))?;
    Ok(redirect_with(href(&id), "Enviamos tu mensaje"))
}
