//! The answer to one question about one or two departments: what the source has, what was already
//! reviewed about it, what it does not say and what a case would keep.

use traza_kit::{At, Digest, Error, List, Result, Str, Text, text::together, time};
use traza_web::{
    Caller, Html, Req, html,
    ui::{self, Tone},
};

use super::{
    super::{
        counts,
        keep::{self, Asked},
    },
    PATH, Topic,
};
use crate::{
    anomalies::{self, Anomaly, Decision, Status},
    api::ask,
    brief::department::{Request, Selection, spelled},
    measures::{Indicator, dated, reading},
    places::Place,
    recipes::{Answer, Delivery, Recipe, YEARS},
};

/// A complete question.
pub struct Question {
    pub topic: Topic,
    pub recipe: &'static Recipe,
    pub places: Vec<&'static Place>,
    pub year: i32,
    pub typed: Str<0, 120>,
}

/// Something strange in an answer, with the conclusion in force.
type Flag = (Anomaly, Option<Decision>);

/// What was read for a question: nothing is asked again after a source stops answering.
struct Readings {
    sides: Vec<counts::Side>,
    failed: Option<(&'static Place, Error)>,
    skipped: Vec<&'static Place>,
}

impl Question {
    pub async fn answer(&self, caller: &Caller) -> Result<Html> {
        let Readings { sides, failed, skipped } = self.read(caller).await;
        let records: Vec<_> = sides.iter().map(|side| &side.answer.record).collect();
        let filter = spelled(&records, &self.typed);
        let found = sides.iter().any(|side| !side.rows(&filter).is_empty());
        let kept = if found { Some(self.kept(caller, &sides, &filter)) } else { None };
        let pair = sides.len() == 2;
        let flags = self.known(caller, &sides)?;
        let results = html! {
            @if let Some((place, error)) = &failed { (unread(place, error, &skipped)) }
            @if found { (warned(&flags, caller)) }
            @else if !sides.is_empty() { (self.nothing(&sides, &filter, &flags, caller)) }
            @if found {
                (counts::bars(self.recipe, &sides, &filter))
                @if pair {
                    @match &kept {
                        Some(Ok((_, drawing))) => (drawing),
                        _ => {},
                    }
                    // Registrations of two years are different businesses, so nothing changed.
                    @if self.topic != Topic::Tourism {
                        div {
                            @for side in &sides {
                                (ui::more(
                                    &format!("Cómo cambió {}", side.place.short()),
                                    counts::table(self.recipe, side, &filter),
                                ))
                            }
                        }
                    }
                } @else {
                    @for side in &sides { (counts::table(self.recipe, side, &filter)) }
                }
            }
            section { h3 { "Lo que estas cifras no dicen" } ul { (self.topic.silent()) } }
            (self.context())
        };
        let heading = html! {
            div.stack.tight {
                h2 { (self.topic.title(&self.places, self.year)) }
                p.muted { (self.topic.meaning(self.year)) (read_on(&sides)) }
            }
        };
        let forms = match kept {
            Some(Ok((request, _))) if keep::allowed(caller) => {
                let title = self.topic.title(&self.places, self.year);
                Some(html! { (request) (keep::forms(caller, &title)?) })
            }
            Some(Err(error)) if keep::allowed(caller) => Some(html! {
                aside { (ui::note(Tone::Warn, "Así no se puede guardar", error.message())) }
            }),
            _ => None,
        };
        Ok(match forms {
            Some(forms) => html! { div.split { div.stack { (heading) (results) } (forms) } },
            None => html! { div.stack { (heading) (results) } },
        })
    }

    async fn read(&self, caller: &Caller) -> Readings {
        let mut readings = Readings { sides: Vec::new(), failed: None, skipped: Vec::new() };
        for place in &self.places {
            if readings.failed.is_some() {
                readings.skipped.push(place);
                continue;
            }
            match ask(caller, self.recipe.id, place.code, self.year).await {
                Ok(answer) => readings.sides.push(counts::Side { place, answer }),
                Err(error) => readings.failed = Some((place, error)),
            }
        }
        readings
    }

    /// What a case would keep, with its drawing.
    fn kept(&self, caller: &Caller, sides: &[counts::Side], filter: &str) -> Result<(Html, Html)> {
        let title = self.topic.title(&self.places, self.year);
        let asked = [Asked::Departments(Request {
            kind: Default::default(),
            question: Text::clip(&title),
            title: Str::clip(title),
            period: self.year,
            group_filter: Str::clip(filter),
            selections: List::new(
                sides.iter().map(|side| self.selection(side)).collect::<Result<_>>()?,
            )
            .map_err(Error::internal)?,
        })];
        let shown = keep::read(caller, &asked)?;
        let drawing = html! { @for one in &shown { (one.drawing) } };
        Ok((keep::request(&asked)?, drawing))
    }

    fn selection(&self, side: &counts::Side) -> Result<Selection> {
        let Answer { record, retained_result_sha256, .. } = &side.answer;
        Ok(Selection {
            label: Str::clip(side.place.short()),
            recipe_id: Str::clip(self.recipe.id),
            department: Str::clip(side.place.code),
            year: self.year,
            run_id: Str::clip(&record.run_id),
            retained_result_sha256: Digest::new(retained_result_sha256.as_str())
                .map_err(Error::internal)?,
        })
    }

    /// Something strange in these answers, unless a reviewer found it was nothing.
    fn known(&self, caller: &Caller, sides: &[counts::Side]) -> Result<Vec<Flag>> {
        let target =
            |side: &counts::Side| anomalies::target(self.recipe.id, side.place.code, self.year);
        let known = caller.read(|tx| {
            sides.iter().map(|side| anomalies::about(tx, &target(side))).collect::<Result<Vec<_>>>()
        })?;
        let open = |(item, _): &Flag| !matches!(item.status, Status::Resolved | Status::Rejected);
        Ok(known.into_iter().flatten().filter(open).collect())
    }

    /// The source answered and has nothing to show.
    fn nothing(
        &self,
        sides: &[counts::Side],
        filter: &str,
        known: &[Flag],
        caller: &Caller,
    ) -> Html {
        let names: Vec<String> = sides.iter().map(|side| side.place.short().to_owned()).collect();
        let empty = sides.iter().all(|side| side.rows("").is_empty());
        let earlier = self.year - 1;
        let before = sides.iter().any(|side| !side.answer.record.empty_periods.contains(&earlier))
            && YEARS.contains(&earlier);
        ui::empty(
            &if empty {
                format!("La fuente no tiene filas de {} para {}", together(&names, "y"), self.year)
            } else {
                format!("Ningún grupo dice «{filter}»")
            },
            html! {
                @if empty {
                    "Eso no quiere decir que no haya actividad. Puede que todavía no se haya publicado."
                    @for flag in known { (concluded(flag, caller)) }
                } @else { "Prueba con una palabra más corta o quita el filtro." }
            },
            html! {
                @if empty && before {
                    (ui::main_btn(&here("anio", Some(&earlier.to_string())), &format!("Ver {earlier}")))
                } @else if !empty {
                    (ui::main_btn(&here("grupo", None), "Quitar el filtro"))
                }
            },
        )
    }

    /// The same departments and year in other DANE figures. They help to read the answer and are
    /// never mixed with it.
    fn context(&self) -> Html {
        let year = self.year.to_string();
        let shown = ["poblacion", "pib", "pib-por-habitante", "pobreza"];
        let lines = shown.into_iter().filter_map(Indicator::get).filter_map(|indicator| {
            let table = indicator.source()?;
            let values = self.places.iter().map(|place| {
                ui::num(reading(table, place, indicator.field, &year).map(|figure| figure.text()))
            });
            let name = html! {
                div { (indicator.name) small { (dated(indicator.table, &year)) } }
            };
            Some(std::iter::once(ui::cell(name)).chain(values).collect())
        });
        let columns = std::iter::once(ui::Column::new("Dato del DANE"))
            .chain(self.places.iter().map(|place| ui::Column::num(place.short())));
        let title = match self.places.as_slice() {
            [only] => format!("Qué tan grande es {}", only.short()),
            _ => "Qué tan grande es cada lugar".into(),
        };
        html! {
            section {
                h3 { (title) }
                (ui::table(columns).label(&title).rows(lines))
                p.row {
                    @for place in &self.places {
                        a href=(place.href()) { "Ver todo sobre " (place.short()) }
                    }
                }
            }
        }
    }
}

/// What to know before using the figures.
fn warned(known: &[Flag], caller: &Caller) -> Html {
    if known.is_empty() {
        return html! {};
    }
    let settled = known.iter().all(|(item, _)| item.status == Status::Accepted);
    let tone = if settled { Tone::Info } else { Tone::Review };
    let body = html! {
        @for flag in known { p { (flag.0.summary) (concluded(flag, caller)) } }
    };
    ui::note(tone, "Mira esto antes de usar las cifras", body)
}

/// What a reviewer wrote about something strange, and the way there for whoever reviews.
fn concluded((item, decision): &Flag, caller: &Caller) -> Html {
    let accepted = decision.as_ref().filter(|_| item.status == Status::Accepted);
    html! {
        @if let Some(decision) = accepted {
            " Una persona lo revisó y anotó «" (decision.reason.trim_end_matches('.')) "»."
        }
        @if caller.can(anomalies::PERMISSION) {
            " " a href={ "/markets/revision/" (item.anomaly_id) } { "Revisar este dato" }
        }
    }
}

/// The address of this page with one parameter changed.
fn here(name: &str, value: Option<&str>) -> String {
    Req::current().map_or_else(|| PATH.into(), |req| req.with_param(name, value))
}

/// When the source was read, and whether that is an old copy.
fn read_on(sides: &[counts::Side]) -> Html {
    let read = |side: &counts::Side| {
        side.answer.record.evidence.iter().filter_map(|proof| At::parse(&proof.retrieved_at)).min()
    };
    let Some(oldest) = sides.iter().filter_map(read).min() else { return html! {} };
    let stale = sides.iter().any(|side| side.answer.cache_status == Delivery::Stale);
    html! {
        " Leído el " (time::moment(oldest)) "."
        @if stale { " La fuente no respondió ahora, y esta es la última copia que hay." }
    }
}

fn unread(place: &Place, error: &Error, skipped: &[&'static Place]) -> Html {
    let title = format!("No pudimos leer las cifras de {}", place.short());
    let names: Vec<String> = skipped.iter().map(|place| place.short().to_owned()).collect();
    ui::note(
        Tone::Warn,
        &title,
        html! {
            p {
                (error.message())
                @if !names.is_empty() { " Por eso tampoco se consultó " (together(&names, "y")) "." }
            }
            p {
                @if error.is("LIVE_DATA_OFF") { a href="/datos" { "Encender consultas en vivo" } }
                @else { a href=(here("cursor", None)) { "Volver a intentar" } }
            }
        },
    )
}
