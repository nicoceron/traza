//! Where the plan of this workspace stands, and the way to pay for one, to change it or to
//! cancel it.

use serde::Deserialize;
use traza_db::{Pepper, Tx};
use traza_kit::{Result, fmt, time, unchecked};
use traza_web::{
    Caller, Fault, Form, Html, Out, Page, Query, Response, Routes, Shared, Via,
    axum::{extract::State, response::IntoResponse},
    html, redirect, redirect_with,
    ui::{self, Mark, Tone},
    viewer,
};

use super::{
    plan_uses,
    plans::{columns, comparison, conditions, dollars, rhythm},
    settings, to_provider,
};
use crate::{
    billing::{Account, Billing, Card, Standing, Status},
    checkout::{self, Choice, Wanted},
    leaving,
    members::Identity,
    plan::{
        self, Every, Plan, plans,
        term::{self, Basis, State as Alive, Term, Tier},
    },
};

const HERE: &str = "/suscripcion";

pub(super) fn routes() -> Routes {
    Routes::new()
        .page(HERE, show)
        .page("/suscripcion/cambiar", confirm)
        .form("/suscripcion/cambiar", change)
        .form("/suscripcion/probar", try_out)
        .form("/suscripcion/pagar", pay)
        .form("/suscripcion/gestionar", manage)
        .form("/suscripcion/seguir", stay)
        .form("/suscripcion/renovar", resume)
}

#[derive(Default, Deserialize)]
#[serde(deny_unknown_fields)]
struct Asked {
    #[serde(default)]
    interval: Every,
    /// Set when Polar sends someone back after paying.
    retorno: Option<u8>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Nothing {}
unchecked!(Asked, Nothing);

/// Everything that decides what this page offers.
struct Scene {
    standing: Standing,
    /// What the workspace had last, when nothing is alive.
    last: Option<Term>,
    /// It can still try the service without paying.
    fresh: bool,
    owner: bool,
    /// Email of who pays.
    payer: String,
    sells: bool,
    returning: bool,
}

async fn show(
    State(app): State<Shared>,
    caller: std::result::Result<Caller, Fault>,
    Query(asked): Query<Asked>,
) -> Out<Response> {
    let caller = match (caller, app.find::<Billing>()) {
        (Ok(caller), Some(_)) if caller.viewer.via == Via::Session => caller,
        (Err(_), Some(_)) => return Ok(redirect("/planes")),
        (_, _) => return Ok(included().into_response()),
    };
    let Some(account) = checkout::own_account(&caller)? else {
        return Ok(covered().into_response());
    };
    let page = settings("Suscripción");
    let billing = checkout::configured(&caller)?;
    // Whoever is back from paying wants to know now, not what was true a minute ago.
    let returning = asked.retorno.is_some();
    let Ok(standing) = billing.standing(&account, returning).await else {
        return Ok(page.body(silent()).into_response());
    };
    let (last, fresh, used) = caller.read(|tx| {
        let last = term::last(tx, &account.tenant)?;
        let identity = Identity::of(tx, &account.owner)?;
        let fresh = last.is_none()
            && identity.is_some_and(|one| term::untried(tx, &caller.pepper, &one).unwrap_or(false));
        Ok((last, fresh, plan::uses(tx)?))
    })?;
    let scene = Scene {
        owner: checkout::manages(&caller, &account),
        payer: account.email,
        sells: billing.sells(false).await,
        standing,
        last,
        fresh,
        returning,
    };
    let page = page.body(html! {
        @if billing.cfg().sandbox { (ui::note(Tone::Info, "", "Este es un ambiente de prueba. Ningún pago es real.")) }
        (state(&scene))
        div.stack.sections id="planes" {
            (plan_uses(&used))
            section {
                h2 { "Planes" }
                (rhythm(asked.interval))
                (columns(asked.interval, scene.own(), |plan| scene.act(plan, asked.interval)))
            }
        }
        section {
            (ui::more("Qué trae cada plan", comparison()))
            (ui::more("Antes de pagar", conditions()))
        }
    });
    Ok(to_provider(&app, page.into_response()))
}

/// Installations that nobody charges for.
fn included() -> Page {
    settings("Esta instalación no necesita suscripción")
        .lead("Traza corre en un equipo de ustedes, así que todo está incluido y no hay nada que pagar.")
        .body(html! { div.row { (ui::main_btn("/", "Ir al inicio")) } })
}

/// Workspaces of the hosted service that its operator pays for.
fn covered() -> Page {
    let body = html! {
        p { "Quien administra esta instalación se encarga del pago. Aquí no tienes nada que pagar." }
    };
    settings("Suscripción").body(section(Mark::Full, "Acceso completo", body))
}

fn silent() -> Html {
    let body = html! {
        p { "Polar no respondió. Si acabas de pagar, no pagues otra vez. Vuelve a mirar en unos minutos." }
        div.row { (ui::btn(HERE, "Volver a consultar")) }
    };
    section(Mark::Due, "No se pudo consultar", body)
}

fn section(mark: Mark, title: &str, body: Html) -> Html {
    let name = viewer().map(|viewer| viewer.workspace).unwrap_or_default();
    html! {
        section id="estado" {
            h2 { (name) }
            p { strong { (ui::mark(mark, title)) } }
            (body)
        }
    }
}

/// Polar confirms a payment a few seconds after sending the person back.
fn waiting() -> Html {
    html! {
        section id="estado" data-poll="4000" data-also="planes" {
            h2 { "Confirmando el pago" }
            p role="status" { "Polar está terminando de procesarlo. Esta parte se actualiza sola." }
            p { "No pagues otra vez. Si en unos minutos sigue igual, revisa tu correo o " a href=(HERE) { "consulta el estado" } "." }
        }
    }
}

fn state(scene: &Scene) -> Html {
    let standing = &scene.standing;
    let status = standing.status();
    if scene.waits() {
        return waiting();
    }
    let mark = match (&standing.term, status) {
        (_, Status::PaymentRequired) | (None, _) => Mark::Due,
        (Some(term), _) if term.canceling || term.basis == Basis::Trial => Mark::Half,
        _ => Mark::Full,
    };
    section(
        mark,
        status.label(),
        html! {
            @for line in scene.lines() { p { (line) } }
            @if scene.owner { (scene.ways()) }
            @else { p { "Los pagos los gestiona " (scene.payer) "." } }
            @if standing.term.as_ref().is_none_or(|term| term.canceling) {
                p { "Si ya no van a usar Traza, pueden " a href=(leaving::HERE) { "descargar o borrar todo" } "." }
            }
        },
    )
}

/// `Equipo por US$ 99 al mes`
fn paid(tier: Tier, every: Every) -> String {
    format!("{} por {} {}", tier.plan().name, dollars(tier.usd(every)), every.label())
}

impl Scene {
    /// Whoever pays is back from Polar, which has not confirmed the payment yet.
    fn waits(&self) -> bool {
        let card = self.standing.term.as_ref().is_some_and(|term| term.basis == Basis::Card);
        self.owner && self.returning && !card && !self.standing.pending
    }

    fn own(&self) -> Option<&'static Plan> {
        let term = self.standing.term.as_ref().filter(|term| term.basis != Basis::Trial);
        term.and_then(|term| match term.tier {
            Tier::Plan(plan) => Some(plan),
            Tier::Before => None,
        })
    }

    /// What the workspace has and until when, one sentence for each thing.
    fn lines(&self) -> Vec<String> {
        let Some(term) = &self.standing.term else { return vec![self.nothing()] };
        let day = |at: traza_kit::At| time::date(at.local_date());
        let ends = day(term.ends);
        let name = &term.tier.plan().name;
        let every = term.every.unwrap_or_default();
        let mut lines = match (term.basis, term.state) {
            (Basis::Trial, _) => vec![format!(
                "Prueban el plan {name} hasta el {ends}. Después pueden seguir leyendo todo lo que guardaron."
            )],
            (Basis::Invoice, _) => {
                vec![format!("Plan {name} hasta el {ends}, pagado con factura.")]
            }
            (Basis::Card, Alive::Late) => vec![format!(
                "El último pago de {} no pasó. Actualiza la tarjeta antes del {} para que puedan seguir guardando trabajo.",
                paid(term.tier, every),
                day(term.until()),
            )],
            (Basis::Card, _) if term.canceling => vec![format!(
                "{}. Ya no se renueva y pueden guardar trabajo hasta el {ends}.",
                paid(term.tier, every)
            )],
            (Basis::Card, _) if term.next.is_some() => vec![format!("{}.", paid(term.tier, every))],
            (Basis::Card, _) => {
                vec![format!("{}. Se renueva el {ends}.", paid(term.tier, every))]
            }
        };
        if matches!(term.tier, Tier::Before) {
            lines.push(
                "Es el precio de antes de los planes. Incluye todo y no tiene límites.".into(),
            );
        }
        if let Some(next) = &term.next
            && let Some(tier) = Tier::parse(&next.plan)
        {
            lines.push(format!("Desde el {} pasan a {}.", day(next.at), paid(tier, next.every)));
        }
        lines
    }

    /// Why a workspace has nothing today.
    fn nothing(&self) -> String {
        let kept = "Todo lo guardado se puede leer y descargar.";
        if self.standing.pending {
            return format!(
                "Hay un pago pendiente. Actualiza la tarjeta para volver a guardar trabajo. {kept}"
            );
        }
        match &self.last {
            Some(term) if term.basis == Basis::Trial => format!(
                "La prueba terminó el {}. {kept} Para guardar trabajo, elige un plan.",
                time::date(term.ends.local_date())
            ),
            Some(term) => format!(
                "El plan terminó el {}. {kept} Para guardar trabajo, elige uno.",
                time::date(term.ends.local_date())
            ),
            None => "Pueden consultar todo. Para guardar trabajo, elige un plan.".into(),
        }
    }

    /// What whoever pays can do with what they already have.
    fn ways(&self) -> Html {
        let term = self.standing.term.as_ref();
        let (trial, days) = plans().trial();
        let way = |action: &str, text: String, main: bool| {
            html! {
                form method="post" action=(action) { button.btn.main[main] type="submit" { (text) } }
            }
        };
        html! {
            div.row {
                @if self.fresh { (way("/suscripcion/probar", format!("Probar {} {days} días", trial.name), true)) }
                @if term.is_some_and(|term| term.canceling) { (way("/suscripcion/renovar", "Renovar de nuevo".into(), true)) }
                @if let Some(term) = term.filter(|term| term.next.is_some()) {
                    (way("/suscripcion/seguir", format!("Seguir con {}", term.tier.plan().name), false))
                }
                @if self.standing.portal { (way("/suscripcion/gestionar", "Pagos y recibos".into(), false)) }
            }
            @if !self.sells && !self.standing.pending && !self.standing.portal {
                p { "Por ahora no se puede pagar. Intenta más tarde." }
            }
        }
    }

    /// What can be done with one of the plans.
    fn act(&self, plan: &'static Plan, every: Every) -> Html {
        let term = self.standing.term.as_ref();
        if !self.owner || self.waits() || term.is_some_and(|term| term.basis == Basis::Invoice) {
            return html! {};
        }
        let Some(term) = term.filter(|term| term.basis == Basis::Card) else {
            if self.standing.pending || !self.sells {
                return html! {};
            }
            return html! {
                form method="post" action="/suscripcion/pagar" {
                    (ui::hidden("plan", &plan.id))
                    (ui::hidden("interval", every))
                    button.btn.main[plan.id == plans().trial().0.id] type="submit" { "Pagar " (plan.name) }
                }
            };
        };
        let same = matches!(term.tier, Tier::Plan(own) if own.id == plan.id);
        let waits =
            term.next.as_ref().is_some_and(|next| next.plan == plan.id && next.every == every);
        if term.state == Alive::Late || term.canceling || waits || same && term.every == Some(every)
        {
            return html! {};
        }
        let text = match (same, every) {
            (true, Every::Year) => "Pagar por año".into(),
            (true, Every::Month) => "Pagar por mes".into(),
            (false, _) => format!("Cambiar a {}", plan.name),
        };
        ui::btn(&format!("/suscripcion/cambiar?plan={}&interval={every}", plan.id), &text)
    }
}

/// Says what a change of plan costs before it happens.
async fn confirm(caller: Caller, Query(wanted): Query<Wanted>) -> Out<Page> {
    let choice = wanted.choice();
    let (_, card) = checkout::changeable(&caller).await?;
    let new = paid(Tier::Plan(choice.plan), choice.every);
    Ok(settings(format!("Pasar a {}", choice.plan.name))
        .crumb(HERE, "Suscripción")
        .lead(format!("Hoy pagan {}.", paid(card.tier, card.every)))
        .body(html! {
            div.stack.narrow {
                p { (effect(&card, choice, &new)) }
                @if matches!(card.tier, Tier::Before) {
                    (ui::note(Tone::Warn, "", "Pierden el precio de antes, que incluye todo sin límites. No se puede volver a él."))
                }
                @let fewer = plans().rank(choice.plan) < plans().rank(card.tier.plan());
                @if fewer { p { "Lo que ya guardaron se queda, aunque pase de lo que incluye " (choice.plan.name) "." } }
                (ui::form("/suscripcion/cambiar", html! {
                    (ui::hidden("plan", &choice.plan.id))
                    (ui::hidden("interval", choice.every))
                    div.row {
                        button.btn.main type="submit" { "Pasar a " (choice.plan.name) }
                        (ui::btn(HERE, "Dejarlo como está"))
                    }
                }))
            }
        }))
}

fn effect(card: &Card, choice: Choice, new: &str) -> String {
    if checkout::starts_today(card, choice) {
        format!(
            "El cambio es hoy. Se cobra a la misma tarjeta la diferencia con lo que ya pagaron, y desde ahí siguen con {new}."
        )
    } else {
        let day = time::date(card.ends.local_date());
        format!(
            "Siguen con lo que tienen hasta el {day}, que ya está pago. Desde ese día pasan a {new}."
        )
    }
}

async fn change(caller: Caller, Form(_, wanted): Form<Wanted>) -> Out<Response> {
    let choice = wanted.choice();
    let (_, card) = checkout::changeable(&caller).await?;
    let today = checkout::starts_today(&card, choice);
    checkout::change(&caller, choice).await?;
    let day = time::date(card.ends.local_date());
    let told = if today {
        format!("Listo. Ya tienen el plan {}.", choice.plan.name)
    } else {
        format!("Listo. El {day} pasan al plan {}.", choice.plan.name)
    };
    Ok(redirect_with(HERE, &told))
}

/// Starts the days without paying in a workspace that never had them.
async fn try_out(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    let account = checkout::paying_account(&caller)?;
    caller.write(|tx| begin(tx, &caller.pepper, &account))?;
    let days = fmt::count(plans().trial().1, "día", "días");
    Ok(redirect_with(HERE, format!("Listo. Tienen {days} para probar.")))
}

fn begin(tx: &Tx, pepper: &Pepper, account: &Account) -> Result<()> {
    let used = term::last(tx, &account.tenant)?.is_some();
    let identity = Identity::of(tx, &account.owner)?.filter(|_| !used).ok_or_else(term::used)?;
    term::begin_trial(tx, pepper, &account.tenant, &identity)
}

async fn pay(caller: Caller, Form(_, wanted): Form<Wanted>) -> Out<Response> {
    Ok(redirect(checkout::checkout(&caller, wanted.choice()).await?))
}

async fn manage(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    Ok(redirect(checkout::portal(&caller).await?))
}

async fn stay(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    checkout::stay(&caller).await?;
    Ok(redirect_with(HERE, "Listo. El plan sigue como estaba."))
}

async fn resume(caller: Caller, _: Form<Nothing>) -> Out<Response> {
    checkout::resume(&caller).await?;
    Ok(redirect_with(HERE, "Listo. El plan se vuelve a renovar."))
}
