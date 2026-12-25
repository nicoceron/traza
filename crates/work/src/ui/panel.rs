//! What the checks of a case say about how its company is watched.

use traza_cases::{ui::Sheet, work::Kind};
use traza_db::Tx;
use traza_kit::Result;
use traza_web::{
    Html, html, on_paper, options,
    ui::{self, Mark},
};

use super::{messages, watches, words};
use crate::{
    refresh::Asked,
    store::{READ, WRITE},
    watch::{self, Activity, Pace, Watch},
    webhook::MANAGE,
};

pub fn panel(tx: &Tx, sheet: &Sheet) -> Result<Option<Html>> {
    let work = &sheet.work;
    if work.kind != Kind::Relationship || Asked::of(work).is_err() || !tx.can(READ) {
        return Ok(None);
    }
    let watched = watch::of_cases(tx, &[work.case_id.as_str()], 1)?.into_iter().next();
    let (writes, tells) = (tx.can(WRITE), tx.can(MANAGE));
    if on_paper() || watched.is_none() && !writes {
        return Ok(None);
    }
    Ok(Some(html! {
        section {
            h3 { "Enterarte si algo cambia" }
            @match &watched {
                Some(watch) => (going(watch)),
                None => (begin(sheet)),
            }
            @if tells {
                p { a href=(messages::about(&work.case_id)) { "Avisar de este caso a otro programa" } }
            }
        }
    }))
}

fn going(watch: &Watch) -> Html {
    let late = matches!(watch.activity, Activity::Failed | Activity::Overdue);
    html! {
        p {
            @if watch.content.enabled {
                "Traza vuelve a leer sus listas " (words::every(watch.content.interval_hours)) ". La próxima lectura es " (watches::next(watch)) "."
            } @else {
                "La vigilancia está en pausa."
            }
        }
        @if late { p { (ui::mark(Mark::Due, "La última lectura no terminó bien")) } }
        div.row { (ui::btn(&watches::place(&watch.watch_id), "Ver cómo se vigila")) }
    }
}

fn begin(sheet: &Sheet) -> Html {
    ui::form(
        watches::NEW,
        html! {
            (ui::hidden("case[]", &sheet.work.case_id))
            (ui::hidden("back", true))
            div.fields.narrow {
                (ui::select("pace", "Volver a leer sus listas", options!(Pace)).value(Pace::Week))
            }
            div.row { button.btn type="submit" { "Vigilar esta empresa" } }
        },
    )
}
