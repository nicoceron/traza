//! The money of one municipality, department or public body.

use traza_access::plan::{self, Product};
use traza_kit::{Error, Result, fmt};
use traza_market::parts::{MAIN, sourced, unread, within};
use traza_territory::{
    map,
    places::{self, Level, Place},
};
use traza_web::{
    Caller, Html, Out, Page, Path, Query, Response, Routes, Topic,
    axum::response::IntoResponse as _,
    follow, html, redirect,
    ui::{self, Origin},
};

use super::{
    Address, closed, files, method, moments, page,
    parts::{Parts, beside, figures, functions, years},
    percent, save,
};
use crate::{
    bodies::{Body, Registry},
    body,
    detail::Detail,
    history::{History, Report},
    money::Budget,
    words::named,
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/markets/{code}/dinero", place_page)
        .page("/markets/{code}/dinero/archivo", place_file)
        .form("/markets/{code}/dinero/caso", save::of_place)
        .page("/markets/dinero/entidades/{number}", body_page)
        .page("/markets/dinero/entidades/{number}/archivo", body_file)
        .form("/markets/dinero/entidades/{number}/caso", save::of_body)
}

/// Whose money it is.
pub(super) struct Subject {
    pub code: String,
    pub place: Option<&'static Place>,
    /// What the Contaduría says of a body that is not the government of a place.
    pub body: Option<Body>,
}

impl Subject {
    pub fn place(code: &str) -> Result<Self> {
        let place = places::get(code).filter(|place| place.level != Level::Center);
        let found = place.map(body::reporting).and_then(|place| Some((place, body::code(place)?)));
        let (place, code) = found.ok_or_else(|| {
            Error::missing(
                "GEOGRAPHY_UNIT_NOT_FOUND",
                "Ese código no es de un departamento ni de un municipio de Colombia.",
            )
        })?;
        Ok(Self { code, place: places::get(place.code), body: None })
    }

    pub async fn body(caller: &Caller, number: &str) -> Result<Self> {
        let registry = Registry::read(&caller.app).await?;
        Ok(Self {
            code: number.to_owned(),
            place: body::place(number),
            body: registry.get(number).cloned(),
        })
    }

    pub fn name(&self, history: Option<&History>) -> String {
        let reported = || history.and_then(|history| history.name.as_deref()).map(named);
        match (self.place, &self.body) {
            (Some(place), _) if place.level == Level::Department => place.short().to_owned(),
            (Some(place), _) => place.name.clone(),
            (_, Some(body)) => body.name.clone(),
            _ => reported().unwrap_or_else(|| "esta entidad".into()),
        }
    }

    pub fn href(&self) -> String {
        match self.place {
            Some(place) => body::href(place),
            None => format!("/markets/dinero/entidades/{}", self.code),
        }
    }

    /// The municipality of the names of its projects.
    pub fn town(&self) -> Option<&'static Place> {
        self.place.or_else(|| self.body.as_ref()?.seat)
    }

    fn head(&self, title: String) -> Page {
        let page = page(title).crumb("/markets/dinero", "Dinero público");
        match self.town() {
            Some(place) => page.crumb(place.href(), place.name.as_str()),
            None => page,
        }
    }
}

async fn place_page(
    caller: Caller,
    Path(code): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    let subject = Subject::place(&code)?;
    if let Some(place) = subject.place.filter(|place| place.code != code) {
        return Ok(redirect(body::href(place)));
    }
    Ok(shown(&caller, &subject, &address).await?.into_response())
}

async fn body_page(
    caller: Caller,
    Path(number): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    let subject = match Subject::body(&caller, &number).await {
        Ok(subject) => subject,
        Err(error) => {
            let page = page("Entidad pública").crumb("/markets/dinero", "Dinero público");
            let what = "la lista de entidades de la Contaduría";
            return Ok(page.body(unread(&error, what)).into_response());
        }
    };
    if subject.place.is_some() {
        return Ok(redirect(subject.href()));
    }
    Ok(shown(&caller, &subject, &address).await?.into_response())
}

async fn place_file(
    caller: Caller,
    Path(code): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    Ok(files::detail(&caller, &Subject::place(&code)?, &address).await?)
}

async fn body_file(
    caller: Caller,
    Path(number): Path<String>,
    Query(address): Query<Address>,
) -> Out<Response> {
    caller.require("geography:read")?;
    let subject = Subject::body(&caller, &number).await?;
    Ok(files::detail(&caller, &subject, &address).await?)
}

/// Waits for the totals of a body. The reading goes on if nobody waits for it any more.
pub(super) async fn history(caller: &Caller, subject: &Subject) -> Result<History> {
    let (app, code) = (caller.app.clone(), subject.code.clone());
    within(MAIN, async move { History::read(&app, &code).await }).await
}

pub(super) async fn detail(caller: &Caller, subject: &Subject, report: &Report) -> Result<Detail> {
    let (app, code, report) = (caller.app.clone(), subject.code.clone(), report.clone());
    within(MAIN, async move { Detail::read(&app, &code, &report).await }).await
}

async fn shown(caller: &Caller, subject: &Subject, address: &Address) -> Result<Page> {
    let title = |name: &str| format!("En qué gasta {name}");
    let history = match history(caller, subject).await {
        Ok(history) => history,
        Err(error) => {
            let what = "las cuentas que publica la Contraloría";
            return Ok(subject.head(title(&subject.name(None))).body(unread(&error, what)));
        }
    };
    let head = subject.head(title(&subject.name(Some(&history))));
    let whole = plan::opens(caller, Product::Place);
    let (year, month) = if whole { (address.anio, address.corte) } else { (None, None) };
    let Some(report) = history.choose(year, month) else {
        return Ok(sourced(head, caller.get(), [&history.evidence], silent(subject)));
    };
    let button = subject
        .place
        .map(|place| follow(caller, &Topic { kind: "place", key: place.code, title: &place.name }));
    let head = head.lead(lead(report));
    if !whole {
        let head = head.actions(html! { @if let Some(button) = &button { (button) } });
        let body = html! {
            (figures(report))
            (closed("En qué gasta y con quién contrata vienen con un plan"))
            (ui::more("Cómo se cuenta", method()))
        };
        return Ok(sourced(head, caller.get(), [&history.evidence], body));
    }
    let order = save::order(caller, subject, report)?;
    let head = head.actions(html! {
        (order)
        @if let Some(button) = &button { (button) }
    });
    let parts = Parts::read(caller, subject, address, report).await;
    let body = html! {
        (moments(report.cut, history.reports.iter().map(|report| report.cut)))
        div.split {
            div.stack.sections {
                (figures(report))
                (functions(report))
                (years(&history, report))
                (parts.draw(address))
                (parts.around(subject))
                (ui::more("Cómo se cuenta", method()))
            }
            aside.stack { (beside(subject)) }
        }
    };
    let evidence = std::iter::once(&history.evidence).chain(parts.evidence());
    let page = sourced(head, caller.get(), evidence, body);
    Ok(if subject.town().is_some() { page.origin(Origin::new(map::CREDIT)) } else { page })
}

/// The whole report in one or two sentences.
pub(crate) fn lead(report: &Report) -> String {
    let this = report.total(Budget::This);
    let before = report.total(Budget::Before);
    let span = report.cut.span();
    let done = this.done().map(|done| format!(", el {}", percent(done))).unwrap_or_default();
    let first = format!(
        "Comprometió {} {span} y ya pagó {}{done}.",
        fmt::cop_short(this.committed),
        fmt::cop_short(this.paid)
    );
    if before.paid.is_zero() {
        return first;
    }
    let earlier = fmt::cop_short(before.paid);
    format!("{first} Además pagó {earlier} de compromisos de años anteriores.")
}

/// A body that never reported.
fn silent(subject: &Subject) -> Html {
    let whose = match (subject.place, &subject.body) {
        (Some(place), _) => body::belonging(place),
        (_, Some(body)) => format!("de {}", body.name),
        _ => "de una entidad con ese código".into(),
    };
    ui::empty(
        "No hay cuentas publicadas",
        html! { "La Contraloría no publica reportes " (whose) "." },
        ui::small_btn("/markets/dinero", "Ver los municipios que sí reportan"),
    )
}
