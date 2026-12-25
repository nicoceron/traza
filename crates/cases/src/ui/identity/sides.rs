//! Two directory records in view, field by field, and what speaks for and against.

use traza_kit::{nit, time};
use traza_web::{
    Html, html,
    ui::{self, cell},
};

use crate::{
    directory,
    resemblance::{self, Weight},
    ui::href,
    work::Evidence,
};

/// The NIT as far as the source shows it.
pub(super) fn number(item: &Evidence) -> Option<String> {
    let ending = || directory::ending(item).map(|ending| format!("terminado en {ending}"));
    directory::tax_id(item).map(|id| nit::display(&id)).or_else(ending)
}

pub(super) fn written(item: &Evidence) -> String {
    number(item).map_or_else(|| "sin NIT publicado".into(), |number| format!("NIT {number}"))
}

/// One of the two records, with the case that keeps it.
pub(super) struct Side<'a> {
    pub label: &'a str,
    pub case: &'a str,
    pub title: &'a str,
    pub item: &'a Evidence,
}

pub(super) const FIELDS: [(&str, &str); 5] = [
    ("city", "Ciudad"),
    ("department", "Departamento"),
    ("address", "Dirección"),
    ("activity", "Actividad económica"),
    ("status", "Estado publicado"),
];

pub(super) fn side_by_side(title: &str, sides: &[Side; 2]) -> Html {
    let [one, other] = sides;
    let plain = |label: &str, a: String, b: String| vec![head(label), cell(a), cell(b)];
    let say = |value: Option<String>| value.unwrap_or_else(|| "La fuente no lo trae".into());
    let mut rows = vec![
        plain("Nombre", one.item.title(), other.item.title()),
        plain("NIT", say(number(one.item)), say(number(other.item))),
    ];
    for (field, label) in FIELDS {
        let [a, b] = [one, other].map(|side| side.item.text(field).map(str::to_owned));
        if a.is_some() || b.is_some() {
            rows.push(plain(label, say(a), say(b)));
        }
    }
    let read = |side: &Side| time::moment(side.item.observed_at);
    rows.push(plain("Leído", read(one), read(other)));
    let kept = |side: &Side| {
        let place = href(side.case, &format!("evidencia#{}", side.item.evidence_id));
        cell(html! { a href=(place) { (side.title) } })
    };
    rows.push(vec![head("Caso"), kept(one), kept(other)]);
    let table = ui::table(["Dato", one.label, other.label]).caption(title);
    html! { (table.rows(rows)) }
}

fn head(label: &str) -> ui::Cell {
    cell(html! { strong { (label) } })
}

pub(super) fn signs(one: &Evidence, other: &Evidence) -> Html {
    let signs = resemblance::compare(one, other);
    html! {
        section {
            h2 { "Lo que se puede ver" }
            div.cols {
                @for &weight in Weight::ALL {
                    div {
                        h3 { (weight.label()) }
                        @if signs.iter().any(|sign| sign.weight == weight) {
                            ul { @for sign in signs.iter().filter(|sign| sign.weight == weight) { li { (sign.text) } } }
                        } @else { p.muted { "Nada en estos registros." } }
                    }
                }
            }
            p.muted { "Esto ayuda a mirar y no decide nada. Confírmalo con el RUT o el certificado de existencia de cada empresa." }
        }
    }
}
