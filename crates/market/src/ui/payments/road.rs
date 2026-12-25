//! Days between receiving an invoice and paying it, drawn as a road on a map: paved up to the day
//! on which half of the invoices were paid, and a track up to three of every four.

use traza_kit::fmt;
use traza_web::{Html, html};

use crate::payments::Pace;

/// Days that a drawing covers, with a line every few of them.
#[derive(Debug, Clone, Copy)]
pub struct Scale {
    pub step: u32,
    lines: u32,
}

impl Scale {
    fn of(days: u32) -> Self {
        let step = [30, 60, 90, 180, 360].into_iter().find(|step| days <= step * 6);
        let step = step.unwrap_or(720);
        Self { step, lines: days.div_ceil(step).max(2) }
    }

    /// One that has room for all of these.
    pub fn for_all<'a>(paces: impl IntoIterator<Item = &'a Pace>) -> Self {
        Self::of(paces.into_iter().filter_map(Pace::most).max().unwrap_or(60))
    }

    fn share(self, days: u32) -> f64 {
        (f64::from(days) / f64::from(self.step * self.lines) * 100.0).min(100.0)
    }

    /// The days of its lines, under them.
    pub fn foot(self) -> Html {
        html! {
            div.foot {
                @for line in 0..=self.lines {
                    @let days = line * self.step;
                    span style=(format!("--x:{:.2}", self.share(days))) { (fmt::int(days)) }
                }
            }
        }
    }
}

/// The road alone, for a row that also has its numbers written.
pub fn strip(pace: &Pace, scale: Scale) -> Html {
    let Some((half, most)) = pace.half().zip(pace.most()) else { return html! {} };
    let (near, far) = (scale.share(half), scale.share(most));
    html! {
        div.way aria-hidden="true" style=(format!("--n:{}", scale.lines)) {
            i style=(format!("--v:{near:.2}")) {}
            i.track style=(format!("--x:{near:.2};--v:{:.2}", far - near)) {}
            b.far style=(format!("--x:{far:.2}")) {}
            b style=(format!("--x:{near:.2}")) {}
        }
    }
}

/// The road of one body, with its numbers beside it. A screen reader finds them in the text that
/// comes before.
pub fn road(pace: &Pace) -> Html {
    let Some((half, most)) = pace.half().zip(pace.most()) else { return html! {} };
    let scale = Scale::of(most.max(30) * 2);
    let days = |days: u32| fmt::count(days, "día", "días");
    html! {
        div.road aria-hidden="true" {
            div.said {
                span.half style=(format!("--x:{:.2}", scale.share(half))) { b { (days(half)) } "la mitad" }
                span.most style=(format!("--x:{:.2}", scale.share(most))) { b { (days(most)) } "tres de cada cuatro" }
            }
            (strip(pace, scale))
            (scale.foot())
            p { "Días desde que recibe la factura" }
        }
    }
}
