//! Sharing a report with someone outside: making a link, seeing whether it was opened and
//! ending it before its time.

use serde::Deserialize;
use traza_kit::{Check, Digest, Error, List, Result, Str, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, redirect_with,
    ui::{self, Choice, Mark, Tone},
};

use super::{
    page, place,
    read::{Known, known},
};
use crate::{
    covered,
    issued::{self, COVERED},
    shares::{self, Created, Kind, Link, NewShare, Reason, Standing, Withdraw},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/informes/{report}/compartir", links)
        .form("/cases/{case}/informes/{report}/compartir", create)
        .form("/cases/{case}/informes/{report}/compartir/{share}/retirar", withdraw)
}

type Report = (String, String);

/// Hours a link may last, from the shortest to the longest.
const TERMS: [(&str, &str); 4] =
    [("1", "Una hora"), ("24", "Un día"), ("72", "Tres días"), ("168", "Siete días")];

/// Links that no longer open and are still in view before folding the rest.
const PAST: usize = 3;

async fn links(caller: Caller, Path((case, report)): Path<Report>) -> Out<Page> {
    caller.require("report:share")?;
    let known = known(&caller, &case, &report)?;
    let state = &known.report.state;
    if !state.status.done() {
        return Err(Error::conflict(
            "SHARE_REPORT_NOT_READY",
            "Este informe todavía no tiene archivos para compartir.",
        )
        .into());
    }
    let (made, receipt) = caller.read(|tx| {
        let copy = state.template_code == COVERED;
        let receipt = copy.then(|| covered::receipt(tx, &report)).transpose()?;
        Ok((shares::links(tx, &report)?, receipt))
    })?;
    let (name, heading) = if receipt.is_some() {
        ("la copia con partes cubiertas", "Compartir la copia")
    } else {
        ("el informe", "Compartir el informe")
    };
    let body = html! {
        div.split {
            div.stack {
                section {
                    h2 { "Qué verá la otra persona" }
                    p { "Verá " (name) " completo tal como está, con los nombres, las notas y los soportes que trae, y podrá descargarlo. No necesita una cuenta. No verá el caso, ni otros informes, ni tus listas." }
                    @if receipt.is_none() && caller.can("report:create") {
                        p { "Si hay algo que no debe ver, primero " a href=(place(&case, &report, "cubrir")) { "cubre esas partes" } " y comparte la copia." }
                    }
                    (outdated(&known))
                }
                section {
                    h2 { "Crear un enlace" }
                    (new_link(&known, receipt.as_ref().map(|receipt| &receipt.sha256)))
                }
            }
            aside.stack { (existing(&known, &made)) }
        }
    };
    Ok(title(&known, heading).body(body))
}

fn title(known: &Known, title: &str) -> Page {
    let (work, state) = (&known.sheet.work, &known.report.state);
    let report = if state.template_code == COVERED { "Copia" } else { "Informe" };
    page(title, &work.case_id, &work.title).crumb(
        place(&work.case_id, &state.report_id, ""),
        format!("{report}, versión {}", known.report.revision),
    )
}

/// The other person cannot know that a report is no longer the last word. Whoever shares must.
fn outdated(known: &Known) -> Html {
    let (now, then) = (known.sheet.work.revision, known.report.revision);
    let lapsed = known.then.content.decision.lapsed(time::today());
    html! {
        @if now > then {
            (ui::note(Tone::Warn, "", html! { "El caso va en la versión " (now) " y este informe habla de la " (then) ". Quien abra el enlace no se entera de lo que cambió." }))
        }
        @if lapsed {
            (ui::note(Tone::Warn, "", "La aprobación de este informe ya venció. Quien lo abra ve la fecha, pero nada le avisa."))
        }
    }
}

fn new_link(known: &Known, copy: Option<&Digest>) -> Html {
    let state = &known.report.state;
    let terms: Vec<Choice> = TERMS.map(|(hours, name)| Choice::new(hours, name)).into();
    ui::form(
        &place(&known.sheet.work.case_id, &state.report_id, "compartir"),
        html! {
            (ui::hidden("expected_case_revision", known.report.revision))
            (ui::hidden("expected_report_version", state.version))
            @if let Some(copy) = copy { (ui::hidden("expected_derivative_sha256", copy)) }
            (ui::text("audience", "Para quién es").min(3).max(500)
                .hint("Solo lo ve tu equipo.")
                .placeholder("Comité de compras de Hospital San Ejemplo ESE"))
            (ui::textarea("rationale", "Por qué lo compartes").min(10).max(2000)
                .hint("Queda en el historial del caso. La otra persona no lo ve."))
            (ui::radios("expires_in_hours", "Cuánto tiempo abre", &terms, "24"))
            (ui::check("full_report_acknowledged", "Lo leí completo y lo puedo compartir así", false, None))
            (ui::submit("Crear enlace"))
        },
    )
}

fn existing(known: &Known, made: &[Link]) -> Html {
    let (open, past): (Vec<_>, Vec<_>) =
        made.iter().partition(|link| link.standing == Standing::Open);
    let list = |links: &[&Link]| {
        html! { ul.items { @for link in links { (entry(known, link)) } } }
    };
    html! {
        section {
            h2 { "Enlaces que abren hoy" }
            @if open.is_empty() {
                p.muted { "Ninguno. Nadie de afuera puede abrir este informe." }
            } @else {
                (list(&open))
            }
        }
        @if !past.is_empty() {
            section {
                h2 { "Enlaces que ya no abren" }
                (list(&past[..past.len().min(PAST)]))
                @if past.len() > PAST {
                    (ui::more(&format!("Ver los otros {}", past.len() - PAST), list(&past[PAST..])))
                }
            }
        }
    }
}

fn entry(known: &Known, link: &Link) -> Html {
    let share = &link.share;
    let state = match link.standing {
        Standing::Open => {
            ui::mark(Mark::Full, &format!("Abre hasta el {}", time::moment(share.expires_at)))
        }
        Standing::Ended => {
            ui::mark(Mark::Open, &format!("Venció el {}", time::moment(share.expires_at)))
        }
        Standing::Withdrawn(at) => {
            ui::mark(Mark::Stop, &format!("Retirado el {}", time::moment(at)))
        }
        Standing::Blocked(_) => ui::mark(Mark::Stop, "Dejó de abrir"),
    };
    html! {
        li {
            div.stack.tight {
                div {
                    h3 { (share.audience) }
                    p { (share.rationale) }
                    p { (state) }
                    @if let Standing::Blocked(why) = link.standing { p { (why) } }
                    div.meta {
                        span { "Lo creó " (known.sheet.names.of(&share.created_by)) " el " (time::date(share.created_at.local_date())) }
                        span { (opened(link)) }
                    }
                }
                @if link.standing == Standing::Open { div { (ending(known, link)) } }
            }
        }
    }
}

fn opened(link: &Link) -> String {
    match link.last {
        Some(last) if link.opened == 1 => format!("Se abrió una vez, el {}", time::moment(last)),
        Some(last) => {
            let times = fmt::int(link.opened);
            format!("Se abrió {times} veces, la última el {}", time::moment(last))
        }
        None => "Nadie lo ha abierto".into(),
    }
}

fn ending(known: &Known, link: &Link) -> Html {
    let share = &link.share;
    let id = format!("retirar-{}", share.share_id);
    let part = format!("compartir/{}/retirar", share.share_id);
    let body = html! {
        p { "El enlace para «" (share.audience) "» deja de abrir de inmediato, también para quien tenga el informe en la pantalla. Lo que ya se descargó no se puede recuperar." }
        (ui::textarea("reason", "Por qué lo retiras").min(10).max(2000))
        div.row { button.btn.danger type="submit" { "Retirar el enlace" } }
    };
    let form = ui::form(&place(&share.case_id, &known.report.state.report_id, &part), body);
    html! {
        (ui::button_dialog(&id, "Retirar el enlace", "small"))
        (ui::dialog(&id, "Retirar el enlace", form))
    }
}

/// The fields have the names of the contract, so what is wrong with one is shown beside it.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ShareForm {
    expected_case_revision: i64,
    expected_report_version: i64,
    expected_derivative_sha256: Option<Digest>,
    audience: Str<3, 500>,
    rationale: Reason,
    expires_in_hours: i64,
    #[serde(default)]
    full_report_acknowledged: bool,
}
unchecked!(ShareForm);

async fn create(
    caller: Caller,
    Path((case, report)): Path<Report>,
    Form(key, form): Form<ShareForm>,
) -> Out<Page> {
    let body = asked(&caller, &case, &report, form)?;
    let made = caller.write(|tx| shares::create(tx, caller.get(), &case, &body, &key))?;
    let known = known(&caller, &case, &report)?;
    Ok(ready(&caller, &known, &made))
}

/// The link is called like its report, and it always opens the page and the PDF. They say the
/// same, so choosing between them would only look like a way to hide something.
fn asked(caller: &Caller, case: &str, report: &str, form: ShareForm) -> Result<NewShare> {
    let version = Some(form.expected_report_version);
    let source = caller.read(|tx| issued::source(tx, caller, case, report, version))?;
    let body = NewShare {
        report_id: Str::new(report).map_err(Error::internal)?,
        expected_case_revision: form.expected_case_revision,
        title: Str::clip(source.input.binding("title").unwrap_or("Informe")),
        audience: form.audience,
        rationale: form.rationale,
        artifact_kinds: List::new(vec![Kind::Html, Kind::Pdf]).map_err(Error::internal)?,
        expires_in_hours: form.expires_in_hours,
        full_report_acknowledged: form.full_report_acknowledged,
        expected_report_version: version,
        expected_derivative_sha256: form.expected_derivative_sha256,
    };
    body.check()?;
    Ok(body)
}

/// The only page that ever shows the link.
fn ready(caller: &Caller, known: &Known, made: &Created) -> Page {
    let share = &made.share;
    let link = format!("{}#share={}", caller.cfg.link("/shared"), made.token);
    let until = time::moment(share.expires_at);
    let message = format!(
        "{} te comparte «{}». Puedes abrirlo hasta el {until}, hora de Colombia.\n{link}",
        known.issuer, share.title
    );
    let back = place(&share.case_id, &share.report_id, "compartir");
    let body = html! {
        div.stack.narrow {
            section {
                h2 { "Copia el enlace ahora" }
                p { "Por seguridad solo se muestra esta vez. Si se pierde, retíralo y crea otro." }
                p { code { (link) } }
                div.row { button.btn.main type="button" data-copy=(link) { "Copiar enlace" } }
                @if caller.cfg.local() {
                    (ui::note(Tone::Warn, "Este enlace solo abre en este computador", "Para que lo use alguien de afuera, Traza tiene que estar publicada en una dirección de internet."))
                }
            }
            section {
                h2 { "Envíalo tú" }
                p { "Traza no manda correos. Quien tenga el enlace puede abrir el informe, así que mándalo solo a quien lo necesita." }
                blockquote.words { (message) }
                div.row { (ui::copy(&message, "Copiar mensaje")) }
            }
            section {
                h2 { "Qué sigue" }
                p { "En la página de los enlaces ves si alguien lo abrió. Ahí también lo puedes retirar antes de que venza." }
                div.row { (ui::btn(&back, "Ver los enlaces de este informe")) }
            }
        }
    };
    title(known, "Enlace creado")
        .crumb(back.clone(), "Compartir")
        .lead(format!("Para «{}». Abre hasta el {until}.", share.audience))
        .body(body)
}

async fn withdraw(
    caller: Caller,
    Path((case, report, share)): Path<(String, String, String)>,
    Form(key, body): Form<Withdraw>,
) -> Out<Response> {
    caller.write(|tx| shares::withdraw(tx, &share, &body, &key))?;
    Ok(redirect_with(place(&case, &report, "compartir"), "Enlace retirado"))
}
