//! What Traza would do with each company, before anything starts.

use traza_access::plan::Compared;
use traza_cases::{policy::Policy, ui::href};
use traza_kit::{Result, error::explain, fmt, nit};
use traza_market::{
    companies::{Company, place_of},
    names,
};
use traza_source::budget::{Admission, admission_of};
use traza_web::{
    Caller, Html, Page, html,
    ui::{self, Choice, Tone},
};

use super::{
    BATCHES, inner,
    new_batch::{Action, Asked, NEW, REVIEW, terms},
    words,
};
use crate::{
    batch::intake::{Fate, Plan, Row, says},
    said::{Reach, Said},
};

/// Companies that the page shows before it folds the list.
const SHOWN: usize = 15;

pub fn page(
    caller: &Caller,
    form: &Asked,
    plan: &Plan,
    policies: &[Policy],
    moved: bool,
) -> Result<Page> {
    let quota = caller.read(|tx| admission_of(tx, &compared(plan)))?;
    let written = fmt::count(plan.rows.len() as i64, "empresa", "empresas");
    let lead = if form.file.is_empty() { written } else { format!("{}, {written}", form.file) };
    Ok(inner("Revisa antes de empezar", BATCHES).crumb(NEW, "Revisar varias").lead(lead).body(html! {
        @if moved {
            (ui::notice(Tone::Review, "Esto es lo que pasaría ahora", "Algo cambió después de lo que viste. Míralo de nuevo y empieza."))
        }
        @if !form.notes.is_empty() {
            (ui::notice(Tone::Info, "Al leer lo que mandaste", html! { @for note in &form.notes { p { (note) } } }))
        }
        (unread(plan))
        @if let Some(error) = &Reach::everything(caller).off {
            (traza_market::unread_all(&[("las listas oficiales", error)]))
        }
        form.fields method="post" action=(REVIEW) {
            input type="hidden" name="_key" value=(traza_db::Key::random().as_str());
            (ui::hidden("file", &form.file))
            (ui::hidden("seen", plan.digest()))
            @for note in &form.notes { (ui::hidden("note[]", note)) }
            (figures(plan))
            (unsolved(plan))
            (companies(plan))
            (repeated(plan))
            (confirm(form, plan, policies, &quota))
        }
    }))
}

/// The companies that would be compared, as the plan of the workspace counts them.
fn compared(plan: &Plan) -> Vec<Compared> {
    let rows = plan.rows.iter().filter(|row| row.fate.goes());
    rows.map(|row| Compared::new(row.name.as_deref().unwrap_or_default(), row.nit.as_deref()))
        .collect()
}

/// A directory that did not answer may be why a company is missing.
fn unread(plan: &Plan) -> Html {
    let failed: Vec<_> =
        plan.failures.iter().map(|(directory, error)| (directory.spoken(), error)).collect();
    traza_market::unread_all(&failed)
}

fn figures(plan: &Plan) -> Html {
    let figures = [
        (plan.count(Fate::goes), "Se revisan"),
        (plan.count(|fate| matches!(fate, Fate::New(_))), "Con un caso nuevo"),
        (plan.count(|fate| matches!(fate, Fate::Repeated(_))), "Repetidas"),
        (plan.count(Fate::waits), "Por resolver"),
    ];
    let figures = figures.into_iter().filter(|(count, _)| *count > 0);
    ui::figures(figures.map(|(count, name)| (fmt::int(count as i64), name)))
}

/// A row that needs nothing more from anybody.
fn kept(row: &Row) -> Html {
    html! {
        (ui::hidden("row[]", &row.written.text))
        (ui::hidden("chosen[]", row.written.chosen.as_deref().unwrap_or_default()))
    }
}

/// Rows that wait for somebody, each one with what it takes to solve it.
fn unsolved(plan: &Plan) -> Html {
    let rows: Vec<&Row> = plan.rows.iter().filter(|row| row.fate.waits()).collect();
    if rows.is_empty() {
        return html! {};
    }
    html! {
        section {
            h2 { "Por resolver" }
            div.fields.narrow {
                @for row in rows { (one(row)) }
                div.row {
                    button.btn type="submit" name="action" value=(Action::Review) formnovalidate { (Action::Review.label()) }
                }
            }
        }
    }
}

fn one(row: &Row) -> Html {
    let text = &row.written.text;
    match &row.fate {
        Fate::Choose(companies) => {
            let choices =
                companies.iter().map(|company| Choice::new(&company.nit, choice(company)));
            html! {
                (ui::hidden("row[]", text))
                (ui::select("chosen[]", &format!("Cuál es {text}"), choices.collect()).optional().placeholder("Elige la empresa").sometimes())
            }
        }
        // Its case is what has to change, not what somebody wrote.
        Fate::Out(code, Some(case)) => {
            let name = row.name.as_deref().unwrap_or(text);
            html! {
                div.field {
                    (kept(row))
                    p { a href=(href(case, "verificaciones")) target="_blank" { (name) } }
                    p.error { (explain(code).unwrap_or("No se puede revisar.")) }
                }
            }
        }
        Fate::Out(code, None) => html! {
            (ui::text("row[]", "Escribiste").value(text).max(1000).sometimes().wrong(explain(code)))
            (ui::hidden("chosen[]", ""))
        },
        _ => kept(row),
    }
}

/// A company among others with the same name.
fn choice(company: &Company) -> String {
    let place = place_of([company]).map(|place| format!(", {place}")).unwrap_or_default();
    format!("{}, NIT {}{place}", names::company(&company.name), nit::display(&company.nit))
}

/// The companies that would be reviewed.
fn companies(plan: &Plan) -> Html {
    let rows: Vec<&Row> = plan.rows.iter().filter(|row| row.fate.goes()).collect();
    if rows.is_empty() {
        return html! {};
    }
    let count = fmt::count(rows.len() as i64, "empresa", "empresas");
    let table = ui::table(["Empresa", "Caso"]).label("Empresas que se revisan").rows(
        rows.iter().map(|row| {
            vec![
                ui::cell(html! { (kept(row)) (named(row)) }),
                ui::cell(match &row.fate {
                    Fate::Case { case, .. } => {
                        html! { a href=(href(case, "")) target="_blank" { "Ya tiene uno" } }
                    }
                    _ => html! { "Se abre uno nuevo" },
                }),
            ]
        }),
    );
    html! {
        section {
            @if rows.len() > SHOWN {
                (ui::more(&format!("Ver las {count} que se revisan"), table))
            } @else {
                h2 { "Se revisan" }
                (table)
            }
        }
    }
}

/// Name and number of a company, and what somebody wrote when it says something else.
fn named(row: &Row) -> Html {
    let text = &row.written.text;
    let name = row.name.as_deref().unwrap_or(text);
    let number = row.nit.as_deref();
    let same_number = nit::parse(text).is_some_and(|written| Some(&*written.base) == number);
    html! {
        (name)
        @if let Some(number) = number { small { "NIT " (nit::display(number)) } }
        @if number.is_some() && !same_number && !says(text, name) { small { "Escribiste " (text) } }
    }
}

fn repeated(plan: &Plan) -> Html {
    let rows = plan.rows.iter().filter_map(|row| match row.fate {
        Fate::Repeated(of) => Some((row, plan.rows.get(of)?)),
        _ => None,
    });
    let rows: Vec<(&Row, &Row)> = rows.collect();
    if rows.is_empty() {
        return html! {};
    }
    let title = fmt::count(rows.len() as i64, "empresa repetida", "empresas repetidas");
    ui::more(
        &title,
        html! {
            ul { @for (row, first) in rows {
                li { (kept(row)) (row.written.text) " es la misma que " (first.written.text) }
            } }
        },
    )
}

/// The last word: what is still pending, the terms and the button.
fn confirm(form: &Asked, plan: &Plan, policies: &[Policy], quota: &Admission) -> Html {
    let (goes, waits) = (plan.count(Fate::goes), plan.count(Fate::waits));
    let [main, more] = terms(form, policies);
    let what = if form.pace.is_some() { "Revisar y vigilar" } else { "Revisar" };
    let without = match waits {
        1 => "Empezar sin la que falta por resolver".to_owned(),
        many => format!("Empezar sin las {many} que faltan por resolver"),
    };
    html! {
        section.narrow {
            (ui::more("Política, vigilancia y nombre de la revisión", html! { div.fields { (main) (more) } }))
            @if goes == 0 {
                p { "Todavía no hay ninguna empresa para revisar." }
            } @else {
                (limit(quota, goes))
                @if waits > 0 {
                    label.option {
                        input type="checkbox" name="leave_out" value="true" required;
                        span { (without) }
                    }
                }
                div.row {
                    button.btn.main type="submit" name="action" value=(Action::Start) {
                        (what) " " (fmt::count(goes as i64, "empresa", "empresas"))
                    }
                }
            }
        }
    }
}

/// Says beforehand that the limit of the month is not enough.
fn limit(quota: &Admission, goes: usize) -> Html {
    let Some(refusal) = &quota.refusal else { return html! {} };
    // Companies that the plan already counted this month are not among the required ones.
    let left = (refusal.limit - refusal.consumed - refusal.reserved).max(0)
        + (goes as i64 - refusal.required).max(0);
    ui::note(
        Tone::Warn,
        "El límite de consumo de este mes no alcanza",
        html! {
            p {
                @if left == 0 { "Ya no queda nada del límite, así que la revisión no puede avanzar." }
                @else { "Alcanza para " (left) " de las " (goes) " empresas. La revisión se detiene ahí." }
                " " a href="/usage" { "Ver el consumo" }
            }
        },
    )
}

/// The lists that a person still has to look at, once for every company of a page.
pub fn by_hand<'a>(
    caller: &Caller,
    companies: impl IntoIterator<Item = &'a Said>,
) -> (Html, Vec<&'static str>) {
    let reach = Reach::of(caller, companies);
    (words::reach(&reach), reach.ids())
}
