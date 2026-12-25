//! Answers of a source that somebody has to look at, for whoever reviews data. A review never
//! changes a figure: it says what the warning beside it is worth.

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Limit, Str, choice, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, redirect_with,
    ui::{self, Choice, Item, Mark, Origin},
};

use super::{page, sectors::Topic};
use crate::anomalies::{self, Anomaly, Conclusion, Decision, Oddity, PERMISSION, Review, Status};

const PATH: &str = "/markets/revision";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(PATH, findings)
        .page("/markets/revision/{anomaly_id}", finding)
        .form("/markets/revision/{anomaly_id}", conclude)
}

choice! {
    #[derive(Default)]
    enum Shown {
        #[default]
        Pending = "pendientes" => "Sin revisar",
        Reviewed = "revisados" => "Revisados",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Wanted {
    #[serde(default)]
    ver: Shown,
    cursor: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Concluded {
    conclusion: Conclusion,
    motivo: Str<1, 5000>,
}
unchecked!(Wanted, Concluded);

async fn findings(caller: Caller, Query(q): Query<Wanted>) -> Out<Page> {
    let statuses: &[Status] = match q.ver {
        Shown::Pending => &[Status::Open, Status::UnderReview],
        Shown::Reviewed => &[Status::Accepted, Status::Resolved, Status::Rejected],
    };
    let search = anomalies::Search {
        statuses: statuses.iter().map(|status| status.as_str().to_owned()).collect(),
        limit: Limit::default(),
        cursor: q.cursor,
        ..Default::default()
    };
    let found = caller.read(|tx| anomalies::list(tx, &search))?;
    let options = [
        (None, Shown::Pending.label().to_owned()),
        (Some(Shown::Reviewed.as_str()), Shown::Reviewed.label().to_owned()),
    ];
    let current = (q.ver != Shown::Pending).then(|| q.ver.as_str());
    Ok(page("Datos por revisar")
        .crumb("/markets/sectores", "Compras, cultivos y turismo")
        .lead(
            "Respuestas de una fuente con algo raro, como un año que quedó vacío. Las cifras se \
             muestran con un aviso hasta que alguien las mire.",
        )
        .body(html! {
            div.stack {
                (ui::chips("ver", current, &options))
                @if found.items.is_empty() { (nothing(q.ver)) }
                @else {
                    section { h2 { (q.ver.label()) } (ui::items(found.items.iter().map(item))) }
                }
                (ui::pager(found.next_cursor.as_deref()))
            }
        }))
}

fn nothing(shown: Shown) -> Html {
    let (title, body) = match shown {
        Shown::Pending => (
            "No hay nada sin revisar",
            "Aquí solo llegan las respuestas que alguien de tu espacio ya consultó. Lo que nadie \
             ha abierto puede tener problemas que todavía no se han visto.",
        ),
        Shown::Reviewed => (
            "Nadie ha revisado nada todavía",
            "Cuando alguien concluya sobre un dato, quedará aquí con su motivo.",
        ),
    };
    ui::empty(title, body, ui::btn("/markets/sectores", "Consultar un sector"))
}

fn item(found: &Anomaly) -> Item {
    Item::new(format!("{PATH}/{}", found.anomaly_id), title(found))
        .body(&found.summary)
        .meta(status(found.status))
        .meta(html! { "Visto por última vez " (time::relative(found.last_seen_at, At::now())) })
}

/// The question, the place and the year of the answer.
fn title(found: &Anomaly) -> String {
    let asked = anomalies::asked(&found.target_id);
    let topic = asked.and_then(|(recipe, place, year)| Some((Topic::of(recipe)?, place, year)));
    topic.map_or_else(|| found.summary.clone(), |(topic, place, year)| topic.title(&[place], year))
}

fn status(status: Status) -> Html {
    let mark = match status {
        Status::Open => Mark::Due,
        Status::UnderReview => Mark::Half,
        Status::Accepted | Status::Resolved | Status::Rejected => Mark::Full,
    };
    ui::mark(mark, status.label())
}

async fn finding(caller: Caller, Path(id): Path<String>) -> Out<Page> {
    let (found, decisions, names) = caller.read(|tx| {
        let found = anomalies::get(tx, &id)?;
        let decisions = anomalies::decisions(tx, &id)?;
        Ok((found, decisions, tx.names()?))
    })?;
    let asked = anomalies::asked(&found.target_id);
    let answer = asked.and_then(|(recipe, place, year)| Some(Topic::of(recipe)?.href(place, year)));
    let what = Oddity::parse(&found.anomaly_type).map_or("Algo raro en la fuente", Oddity::label);
    let origins = found.evidence.iter().map(|proof| {
        let origin = Origin::new(proof.label.replace(" · ", ", "));
        let origin = match &proof.uri {
            Some(uri) => origin.href(&**uri),
            None => origin,
        };
        match proof.as_of {
            Some(at) => origin.at(at),
            None => origin,
        }
    });
    Ok(page(title(&found))
        .crumb(PATH, "Datos por revisar")
        .lead(&found.summary)
        .actions(html! { @if let Some(answer) = &answer { (ui::btn(answer, "Ver las cifras")) } })
        .origins(origins)
        .body(html! {
            div.split {
                div.stack {
                    (ui::facts([
                        ("Qué pasa", html! { (what) }),
                        ("Estado", status(found.status)),
                        ("Visto por primera vez", html! { (time::moment(found.first_seen_at)) }),
                        ("Visto por última vez", html! { (time::moment(found.last_seen_at)) }),
                    ]))
                    section {
                        h2 { "Qué se ha concluido" }
                        @if decisions.is_empty() {
                            p.muted { "Nadie lo ha revisado. El aviso se muestra junto a las cifras." }
                        } @else { (history(&decisions, &names)) }
                    }
                }
                aside { section { h2 { "Tu conclusión" } (conclusion(&found)) } }
            }
        }))
}

fn history(decisions: &[Decision], names: &Names) -> Html {
    let entries: Vec<_> = decisions
        .iter()
        .map(|decision| {
            let name = names.of(&decision.reviewer_id);
            let what = html! { (name) " concluyó «" (concluded(decision)) "»" };
            (decision.created_at, what, Some(html! { (decision.reason) }))
        })
        .collect();
    ui::history(&entries)
}

/// What a kept decision meant. Accepting and correcting are kept with the same word.
fn concluded(decision: &Decision) -> &'static str {
    match decision.decision.as_str() {
        "approve" => "Es cierto",
        "reject" => Conclusion::Reject.label(),
        _ => Conclusion::More.label(),
    }
}

fn conclusion(found: &Anomaly) -> Html {
    let hint = |conclusion: &Conclusion| match conclusion {
        Conclusion::Accept => "El aviso sigue junto a las cifras, con lo que escribas.",
        Conclusion::Resolve => "El aviso se quita. Vuelve si aparece en una lectura nueva.",
        Conclusion::Reject => "El aviso se quita.",
        Conclusion::More => "El aviso sigue y queda en revisión.",
    };
    let choices: Vec<Choice> = Conclusion::ALL
        .iter()
        .map(|one| Choice::new(one.as_str(), one.label()).hint(hint(one)))
        .collect();
    ui::form(
        &format!("{PATH}/{}", found.anomaly_id),
        html! {
            (ui::radios("conclusion", "Qué encontraste", &choices, ""))
            (ui::textarea("motivo", "Por qué").max(5000)
                .placeholder("Lo que revisaste y lo que hay que tener en cuenta"))
            p.muted { "Las cifras no cambian. Quien las vea leerá tu conclusión." }
            (ui::submit("Guardar conclusión"))
        },
    )
}

async fn conclude(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Concluded>,
) -> Out<Response> {
    caller.require(PERMISSION)?;
    let body =
        Review { decision: form.conclusion, reason: form.motivo, evidence: Default::default() };
    caller.write(|tx| anomalies::review(tx, &id, &body, &key))?;
    Ok(redirect_with(format!("{PATH}/{id}"), "Conclusión guardada"))
}
