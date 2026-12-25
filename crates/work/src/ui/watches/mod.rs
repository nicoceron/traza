//! Companies whose lists Traza reads again every so often.

mod begin;
mod one;

use serde::Deserialize;
use traza_db::Names;
use traza_kit::{At, Str, choice, text::mentions, unchecked};
use traza_web::{
    Caller, Html, Out, Page, Query, Routes, html,
    ui::{self, Column},
};

use super::{listing, words};
use crate::{
    store::WRITE,
    watch::{self, Activity, Watch},
};
use begin::watch_more;

const HERE: &str = "/work/seguimientos";
pub const NEW: &str = "/work/seguimientos/nuevo";
const EACH: usize = 50;
/// Watches that the list can order at once.
const MOST: usize = 5_000;

pub fn routes() -> Routes {
    Routes::new()
        .page(HERE, list)
        .page(NEW, begin::new)
        .form(NEW, begin::create)
        .page("/work/seguimientos/{watch}", one::one)
        .form("/work/seguimientos/{watch}", one::save)
        .form("/work/seguimientos/{watch}/leer", one::read_now)
        .form("/work/seguimientos/{watch}/pausa", one::pause)
}

pub fn place(id: &str) -> String {
    format!("{HERE}/{id}")
}

choice! {
    enum Shown {
        Attention = "atencion" => "Necesitan a alguien",
        Mine = "mias" => "A mi cargo",
        Paused = "pausa" => "En pausa",
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    q: Str<0, 120>,
    ver: Option<Shown>,
    pagina: Option<usize>,
}

unchecked!(Asked);

impl Shown {
    fn has(self, watch: &Watch, me: &str) -> bool {
        match self {
            Self::Attention => matches!(watch.activity, Activity::Failed | Activity::Overdue),
            Self::Mine => *watch.content.owner == *me,
            Self::Paused => watch.activity == Activity::Paused,
        }
    }
}

async fn list(caller: Caller, Query(asked): Query<Asked>) -> Out<Page> {
    let opens = caller.can("case:create") && caller.can(WRITE);
    let me = caller.viewer.principal.as_str();
    let start = || html! { @if opens { (ui::main_btn(&watch_more(), "Vigilar empresas")) } };
    Ok(caller.read(|tx| {
        let all = watch::board(tx, MOST)?;
        if all.is_empty() {
            return listing(tx, "Empresas vigiladas", ui::empty(
                "Entérate cuando algo cambie",
                "Traza vuelve a leer las listas oficiales de cada empresa y te dice si aparece en una nueva.",
                start(),
            ));
        }
        let names = tx.names()?;
        let count = |shown: Shown| all.iter().filter(|watch| shown.has(watch, me)).count();
        let options: Vec<_> = std::iter::once((None, format!("Todas ({})", all.len())))
            .chain(Shown::ALL.iter().map(|shown| {
                (Some(shown.as_str()), format!("{} ({})", shown.label(), count(*shown)))
            }))
            .collect();
        let found: Vec<&Watch> = all
            .iter()
            .filter(|watch| asked.ver.is_none_or(|shown| shown.has(watch, me)))
            .filter(|watch| asked.q.is_empty() || mentions(&watch.content.title, &asked.q))
            .collect();
        let pages = found.len().div_ceil(EACH).max(1);
        let page = asked.pagina.unwrap_or(1).clamp(1, pages);
        let shown = &found[(page - 1) * EACH..(page * EACH).min(found.len())];
        let body = html! {
            (ui::swap_form(HERE, "#vigiladas", html! {
                @if let Some(shown) = asked.ver { (ui::hidden("ver", shown)) }
                div.filters { (ui::search("q", "Buscar").value(&asked.q).max(120).placeholder("Nombre de la empresa")) }
            }))
            div id="vigiladas" .stack {
                (ui::chips("ver", asked.ver.map(Shown::as_str), &options))
                @if found.is_empty() { p data-say { "Ninguna empresa vigilada coincide." } }
                @else { (table(shown, &names)) (ui::pager_for(page, pages)) }
            }
        };
        Ok(listing(tx, "Empresas vigiladas", body)?.actions(start()))
    })?)
}

fn table(watches: &[&Watch], names: &Names) -> Html {
    let columns = [
        Column::new("Empresa"),
        Column::new("Estado"),
        Column::new("Última lectura"),
        Column::new("Próxima"),
        Column::new("A cargo de"),
    ];
    let table = ui::table(columns).label("Empresas vigiladas").rows(watches.iter().map(|watch| {
        let content = &watch.content;
        vec![
            ui::cell(html! {
                a href=(place(&watch.watch_id)) { (content.title) }
                small { (words::every(content.interval_hours)) }
            }),
            ui::cell(html! {
                (words::activity(watch.activity))
                @if let (true, Some(code)) = (content.enabled, &watch.last_error) { small { (words::reason(code)) } }
            }),
            ui::cell(match watch.last_success {
                Some(at) => words::moment(at),
                None => html! { span.muted { "Todavía no" } },
            }),
            ui::cell(next(watch)),
            ui::cell(names.of(&content.owner)),
        ]
    }));
    html! { (table) }
}

/// When a watch reads again. An hour that already came is about to be read.
pub fn next(watch: &Watch) -> Html {
    match (watch.content.enabled, watch.next_due) {
        (false, _) => html! { span.muted { "En pausa" } },
        (true, at) if at <= At::now() => html! { "En unos momentos" },
        (true, at) => words::moment(at),
    }
}
