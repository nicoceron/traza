//! Until when each case is kept, who may open it and what must not be deleted.

use chrono::{NaiveDate, NaiveTime, TimeDelta};
use serde::Deserialize;
use traza_db::{AuditEvent, Names};
use traza_kit::{At, Error, Str, choice, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Query, Response, Routes, html, options, redirect_with,
    ui::{self, Column, Mark, Section, Tab, Tone, cell},
};

use super::href;
use crate::{
    folder,
    lifecycle::{
        self, Access, ChangeHold, ChangeLifecycle, Hold, Kept, Lifecycle, Reason, Standing,
    },
    quarantine::{self, Action, QuarantineEvent, SetQuarantine},
    retention::{self, RetentionPlan},
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/lifecycle", list)
        .page("/lifecycle/{case}", one)
        .form("/lifecycle/{case}", change)
        .form("/lifecycle/{case}/ordenes", hold)
        .form("/lifecycle/{case}/ordenes/{hold}", release)
        .form("/lifecycle/{case}/ocultar", hide)
}

/// What the workspace keeps: cases, documents and reports. Each part belongs to one slice.
pub fn lifecycle_tabs() -> Html {
    ui::tabs(
        "Qué se conserva",
        &[
            Tab::new("/lifecycle", "Casos"),
            Tab::new("/lifecycle/documentos", "Documentos"),
            Tab::new("/lifecycle/informes", "Informes"),
        ],
    )
}

/// Last day, in Colombia, that something kept until `at` can still be opened.
fn last_day(at: At) -> NaiveDate {
    (at - TimeDelta::seconds(1)).local_date()
}

/// The instant when `day` ends in Colombia.
fn end_of(day: NaiveDate) -> At {
    At::new(day.and_time(NaiveTime::MIN).and_utc()) + TimeDelta::hours(24 + 5)
}

/// `Hasta el 24 dic 2026`, and whether that day has passed.
pub(super) fn until(value: Option<At>) -> String {
    match value {
        None => "Sin fecha".into(),
        Some(at) if at <= At::now() => format!("Hasta el {}, ya pasó", time::date(last_day(at))),
        Some(at) => format!("Hasta el {}", time::date(last_day(at))),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Filters {
    #[serde(default)]
    q: Str<0, 120>,
    estado: Option<Standing>,
    cursor: Option<String>,
}
unchecked!(Filters);

async fn list(caller: Caller, Query(filters): Query<Filters>) -> Out<Page> {
    let (page, operator) = caller.read(|tx| {
        let cursor = filters.cursor.as_deref();
        let page = lifecycle::list(tx, &filters.q, filters.estado, cursor, 25)?;
        Ok((page, quarantine::operator(tx)?))
    })?;
    let any = !filters.q.is_empty() || filters.estado.is_some() || filters.cursor.is_some();
    let choices: Vec<_> = options!(Standing)
        .into_iter()
        .filter(|choice| operator || choice.value != Standing::Hidden.as_str())
        .collect();
    Ok(Page::new("Conservación", Section::Settings)
        .lead("Hasta cuándo se guarda cada caso y quién puede abrirlo. Restringir un caso o llegar a su fecha lo oculta para todos, pero no borra nada.")
        .body(html! {
            (lifecycle_tabs())
            (ui::swap_form("/lifecycle", "#conservados", html! {
                div.filters {
                    (ui::search("q", "Buscar por título").value(&filters.q))
                    (ui::select("estado", "Cómo se conserva", choices).optional().placeholder("Todos").maybe(filters.estado))
                }
            }))
            div id="conservados" .stack {
                @if page.items.is_empty() && any {
                    (ui::empty("Ningún caso coincide", "Prueba con otra palabra o quita el filtro.", ui::btn("/lifecycle", "Ver todos")))
                } @else if page.items.is_empty() {
                    (ui::empty("Todavía no hay casos", "Cuando alguien abra uno, aquí decides hasta cuándo se guarda.", ui::btn("/cases", "Ir a los casos")))
                } @else {
                    @let shown = fmt::count(page.items.len() as i64, "caso", "casos");
                    (ui::table([Column::new("Caso"), Column::new("Acceso"), Column::new("Se conserva"), Column::new("Órdenes de conservar")])
                        .caption(format!("{}{shown} y hasta cuándo se conservan", if page.next_cursor.is_some() { "Más de " } else { "" }))
                        .rows(page.items.iter().map(|item| vec![
                            cell(html! { a href=(address(&item.case_id)) { (item.title) } }),
                            cell(access(item)),
                            cell(until(item.retain_until)),
                            cell(html! {
                                @if item.holds == 0 { span.muted { "Ninguna" } }
                                @else { (fmt::count(item.holds, "activa", "activas")) }
                            }),
                        ])))
                    (ui::pager(page.next_cursor.as_deref()))
                }
            }
            @if caller.can("membership:manage") {
                p.muted { "Si la empresa deja de usar Traza, puedes " a href="/lifecycle/cerrar" { "cerrar el espacio" } "." }
            }
        }))
}

fn access(item: &Kept) -> Html {
    if item.hidden {
        ui::mark(Mark::Stop, "Oculto")
    } else if item.access == Access::Restricted {
        ui::mark(Mark::Stop, "Restringido")
    } else if item.retain_until.is_some_and(|end| end <= At::now()) {
        ui::mark(Mark::Stop, "Cerrado por fecha")
    } else {
        ui::mark(Mark::Full, "Abierto")
    }
}

fn address(case: &str) -> String {
    format!("/lifecycle/{case}")
}

/// Everything the page of one case says.
struct Record {
    title: String,
    /// Version of the folder, which the quarantine ledger refers to.
    version: i64,
    visible: bool,
    value: Lifecycle,
    plan: RetentionPlan,
    history: Vec<AuditEvent>,
    /// `None` for everyone but the operator.
    ledger: Option<Vec<QuarantineEvent>>,
    names: Names,
}

async fn one(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let record = caller.read(|tx| {
        let value = lifecycle::get(tx, &case)?;
        let ledger =
            if quarantine::operator(tx)? { Some(quarantine::ledger(tx, &case)?) } else { None };
        let folder: Option<(String, i64, bool)> = tx.one(
            "SELECT c.title, c.version, EXISTS (SELECT 1 FROM cases_active_quarantine q
                WHERE q.tenant_id = c.tenant_id AND q.case_id = c.case_id)
             FROM cases_case c WHERE c.tenant_id = ? AND c.case_id = ?",
            (tx.tenant()?, &case),
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )?;
        // Someone who does not run the installation cannot learn that a hidden case exists.
        let (title, version, _) = folder
            .filter(|folder| !folder.2 || ledger.is_some())
            .ok_or_else(|| Error::missing("CASE_NOT_FOUND", "Ese caso no existe en tu espacio."))?;
        Ok(Record {
            title,
            version,
            visible: folder::visible(tx, &case).is_ok(),
            value,
            plan: retention::plan(tx, &case)?,
            history: tx.history("case_lifecycle", &case, None, 50)?.items,
            ledger,
            names: tx.names()?,
        })
    })?;
    let value = &record.value;
    Ok(Page::new(record.title.as_str(), Section::Settings)
        .crumb("/lifecycle", "Conservación")
        .lead(standing(&record))
        .actions(html! {
            @if record.visible && caller.can("case:read") { (ui::btn(&href(&case, ""), "Abrir el caso")) }
        })
        .body(html! {
            div.split {
                div.stack {
                    section { h2 { "Acceso y fecha" } (access_form(value)) }
                    (holds(value, &record.names))
                    @if let Some(ledger) = &record.ledger { (operator(&record, ledger)) }
                }
                aside.stack {
                    (deletion(&record.plan))
                    section {
                        h2 { "Lo que ha cambiado" }
                        @if record.history.is_empty() {
                            p.muted { "Nadie ha cambiado cómo se conserva este caso." }
                        } @else {
                            (ui::history(&record.history.iter().map(|event| change_of(event, &record.names)).collect::<Vec<_>>()))
                        }
                    }
                }
            }
        }))
}

/// One sentence with who can open the case today.
fn standing(record: &Record) -> String {
    let value = &record.value;
    let hidden = record.ledger.as_ref().and_then(|ledger| ledger.first());
    if hidden.is_some_and(|event| event.action == Action::Quarantine) {
        return "Está oculto. Para el resto del espacio este caso no existe.".into();
    }
    if value.access == Access::Restricted {
        return "Está restringido. Nadie puede abrirlo, encontrarlo ni usar los enlaces de sus informes.".into();
    }
    match value.retain_until {
        None => "Está abierto y se conserva sin fecha de cierre.".into(),
        Some(end) if end <= At::now() => format!(
            "Se conservaba hasta el {}. Desde entonces nadie puede abrirlo.",
            time::date(last_day(end))
        ),
        Some(end) => format!(
            "Está abierto. Se puede abrir hasta el {} y después deja de verse.",
            time::date(last_day(end))
        ),
    }
}

fn access_form(value: &Lifecycle) -> Html {
    let choices = [
        ui::Choice::new(Access::Active.as_str(), Access::Active.label())
            .hint("Lo ve quien tenga permiso para ver los casos."),
        ui::Choice::new(Access::Restricted.as_str(), Access::Restricted.label()).hint(
            "Deja de aparecer para todos y los enlaces de sus informes dejan de funcionar. Aquí lo puedes abrir de nuevo.",
        ),
    ];
    ui::form(
        &address(&value.case_id),
        html! {
            (ui::hidden("version", value.version))
            (ui::radios("access", "Quién lo puede abrir", &choices, value.access.as_str()))
            (ui::date("until", "Último día para abrirlo").optional().maybe(value.retain_until.map(last_day))
                .hint("Al día siguiente deja de aparecer para todos. No se borra, y aquí puedes ampliar la fecha."))
            (ui::textarea("reason", "Por qué lo cambias").min(10).max(2000)
                .placeholder("La relación terminó y la política pide guardarlo cinco años"))
            (ui::submit("Guardar acceso y fecha"))
        },
    )
}

fn holds(value: &Lifecycle, names: &Names) -> Html {
    let active: Vec<&Hold> = value.held().collect();
    let past: Vec<&Hold> = value.holds.iter().filter(|hold| hold.released_at.is_some()).collect();
    html! {
        section id="ordenes" {
            h2 { "Órdenes de conservar" }
            p.muted { "Mientras haya una, nada de este caso se puede borrar, aunque pase su fecha. No le da acceso a nadie." }
            @if active.is_empty() {
                p { "Este caso no tiene órdenes activas." }
            } @else {
                ul.items { @for hold in &active { li {
                    div {
                        p { (hold.reason) }
                        div.meta { span { (names.of(&hold.created_by)) } span { (time::moment(hold.created_at)) } }
                    }
                    div.aside { (release_dialog(value, hold)) }
                } } }
            }
            div.row { (ui::button_dialog("ordenar", "Ordenar que se conserve", "small")) }
            (ui::dialog("ordenar", "Ordenar que se conserve", ui::form(&format!("{}/ordenes", address(&value.case_id)), html! {
                (ui::hidden("version", value.version))
                (ui::textarea("reason", "Por qué no se puede borrar").min(10).max(2000)
                    .placeholder("Hay una reclamación en curso y estos papeles son prueba"))
                (ui::submit("Ordenar que se conserve"))
            })))
            @if !past.is_empty() {
                (ui::more(&fmt::count(past.len() as i64, "orden levantada", "órdenes levantadas"), html! {
                    @if value.holds_history_truncated { p.muted { "Solo se muestran las más recientes." } }
                    ul.items { @for hold in &past { li { div {
                        p { (hold.reason) }
                        @if let Some(reason) = &hold.release_reason { p { "Se levantó porque " (lower(reason)) } }
                        div.meta {
                            @if let Some(who) = &hold.released_by { span { (names.of(who)) } }
                            @if let Some(at) = hold.released_at { span { (time::moment(at)) } }
                        }
                    } } } }
                }))
            }
        }
    }
}

/// Continues a sentence with what someone wrote as their own.
fn lower(text: &str) -> String {
    let mut letters = text.chars();
    let first = letters.next().into_iter().flat_map(char::to_lowercase);
    first.chain(letters).collect()
}

fn release_dialog(value: &Lifecycle, hold: &Hold) -> Html {
    let id = format!("levantar-{}", hold.hold_id);
    let action = format!("{}/ordenes/{}", address(&value.case_id), hold.hold_id);
    let last = value.held().count() == 1;
    html! {
        (ui::button_dialog(&id, "Levantar", "small"))
        (ui::dialog(&id, "Levantar la orden", ui::form(&action, html! {
            p { "«" (hold.reason) "»" }
            p.muted {
                @if last { "Es la única orden activa. Sin ella, el caso depende solo de su fecha." }
                @else { "Las otras órdenes siguen activas." }
            }
            (ui::hidden("version", value.version))
            (ui::textarea("reason", "Por qué ya no hace falta").min(10).max(2000))
            (ui::submit("Levantar la orden"))
        })))
    }
}

/// What stands between this case and being deleted.
fn deletion(plan: &RetentionPlan) -> Html {
    let kept: Vec<String> = plan.kept().collect();
    let size: i64 = plan.managed_objects.iter().map(|file| file.size_bytes).sum();
    html! {
        section {
            h2 { "Si alguien quisiera borrarlo" }
            @if plan.eligible_for_review {
                p { "Ya cumple las condiciones para revisar su borrado." }
            } @else {
                ul { @for blocker in &plan.blockers { li { (blocker.label()) } } }
            }
            p { "Desde aquí no se borra nada." }
            h3 { "Lo que guarda Traza" }
            @if kept.is_empty() { p.muted { "Solo el título y sus datos básicos." } }
            @else { ul { @for line in &kept { li { (line) } } } }
            @if !plan.managed_objects.is_empty() {
                (ui::more(&format!("{} de informes, {}", fmt::count(plan.managed_objects.len() as i64, "archivo", "archivos"), fmt::bytes(size.unsigned_abs())), html! {
                    ul { @for file in &plan.managed_objects { li {
                        (file.artifact_kind.to_uppercase()) ", " (fmt::bytes(file.size_bytes.unsigned_abs())) br;
                        code { (file.sha256) }
                    } } }
                }))
            }
            (ui::more("Lo que quedaría por hacer", html! {
                ul {
                    li { "Los documentos se borran desde su propia pestaña. Los archivos de los informes necesitan un borrado con comprobante." }
                    li { "La evidencia y el historial no se pueden editar. Borrarlos necesita una aprobación aparte que conserve lo mínimo del registro." }
                    li { "También hay que revisar índices, copias temporales y respaldos." }
                    li { "Lo que alguien ya descargó o copió no se puede recuperar." }
                }
            }))
        }
    }
}

/// A change in the history, with the reason someone gave.
fn change_of(event: &AuditEvent, names: &Names) -> (At, Html, Option<Html>) {
    let who = names.of(&event.principal_id);
    let what = match event.event.event_type.as_str() {
        "case_lifecycle_updated" => "cambió el acceso o la fecha",
        "case_hold_created" => "ordenó conservarlo",
        "case_hold_released" => "levantó una orden de conservar",
        _ => "hizo un cambio",
    };
    let reason = event.event.metadata.get("reason").and_then(|reason| reason.as_str());
    let title = html! { (who) " " (what) };
    (event.created_at, title, reason.map(|reason| html! { (reason) }))
}

choice! {
    /// Why the operator hides a case. The ledger keeps the code, never a sentence about it.
    enum HideReason {
        Synthetic = "SYNTHETIC_CONTENT" => "Se creó con datos de prueba",
        Mixed = "MIXED_IDENTITIES" => "Mezcla datos de personas o empresas distintas",
        Unauthorized = "UNAUTHORIZED_CONTENT" => "Tiene información que no debía guardarse aquí",
        Request = "AUTHORITY_OR_OWNER_REQUEST" => "Lo pidió una autoridad o el dueño de los datos",
    }
}

choice! {
    enum ShowReason {
        Cleared = "REVIEWED_AND_CLEARED" => "Se revisó y puede volver a verse",
        Mistake = "HIDDEN_BY_MISTAKE" => "Se ocultó por error",
    }
}

/// The words for a reason, also for codes written by hand in the past.
fn reason_of(code: &str) -> &'static str {
    let hide = HideReason::parse(code).map(HideReason::label);
    hide.or_else(|| ShowReason::parse(code).map(ShowReason::label)).unwrap_or("Otro motivo")
}

/// Only whoever runs the installation sees this part.
fn operator(record: &Record, ledger: &[QuarantineEvent]) -> Html {
    let last = ledger.first();
    let hidden = last.is_some_and(|event| event.action == Action::Quarantine);
    let form = |choices, action: Action, button: &str| {
        ui::form(
            &format!("{}/ocultar", address(&record.value.case_id)),
            html! {
                (ui::hidden("version", record.version))
                @if let Some(event) = last { (ui::hidden("last", &event.event_id)) }
                (ui::hidden("action", action))
                (ui::select("code", "Motivo", choices))
                div.row { button.btn.danger[action == Action::Quarantine] type="submit" { (button) } }
            },
        )
    };
    let entries: Vec<_> = ledger
        .iter()
        .map(|event| {
            let who = record.names.of(&event.principal_id);
            let what = event.action.label().to_lowercase();
            let detail = html! { (reason_of(&event.reason_code)) };
            (event.created_at, html! { (who) " " (what) }, Some(detail))
        })
        .collect();
    html! {
        section id="ocultar" {
            h2 { "Ocultarlo por completo" }
            p.muted { "Solo lo ves tú, porque administras esta instalación. Un caso oculto deja de existir para todos, también para quien lo creó y para quien maneja la conservación. No cambia ni borra nada." }
            @if hidden {
                (ui::note(Tone::Warn, "Este caso está oculto", form(options!(ShowReason), Action::Restore, "Volver a mostrar el caso")))
            } @else {
                (ui::more("Ocultar este caso", form(options!(HideReason), Action::Quarantine, "Ocultar el caso")))
            }
            @if !entries.is_empty() { (ui::history(&entries)) }
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Change {
    version: i64,
    access: Access,
    until: Option<NaiveDate>,
    reason: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct HoldForm {
    version: i64,
    reason: Reason,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct HideForm {
    version: i64,
    last: Option<String>,
    action: Action,
    code: String,
}
unchecked!(Change, HoldForm, HideForm);

async fn change(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Change>,
) -> Out<Response> {
    let value = caller.write(|tx| {
        // The page shows a day. A date nobody touched keeps the exact instant it had.
        let kept = lifecycle::get(tx, &case)?.retain_until;
        let same = kept.map(last_day) == form.until;
        if !same && form.until.is_some_and(|day| day < time::today()) {
            return Err(Error::validation(Some("until".into()), "RETENTION_DATE_PAST"));
        }
        let body = ChangeLifecycle {
            expected_version: form.version,
            access: form.access,
            retain_until: if same { kept } else { form.until.map(end_of) },
            reason: form.reason,
        };
        lifecycle::update(tx, &case, &body, &key)
    })?;
    let message = match (value.access, value.retain_until) {
        (Access::Restricted, _) => "El caso quedó restringido. Nadie puede abrirlo.".into(),
        (Access::Active, None) => "El caso quedó abierto y sin fecha.".into(),
        (Access::Active, Some(end)) => {
            format!("El caso quedó abierto hasta el {}.", time::date(last_day(end)))
        }
    };
    Ok(redirect_with(address(&case), message))
}

async fn hold(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<HoldForm>,
) -> Out<Response> {
    let body = ChangeHold { expected_version: form.version, reason: form.reason };
    caller.write(|tx| lifecycle::hold(tx, &case, &body, &key))?;
    Ok(redirect_with(format!("{}#ordenes", address(&case)), "Quedó la orden de conservar el caso"))
}

async fn release(
    caller: Caller,
    Path((case, hold)): Path<(String, String)>,
    Form(key, form): Form<HoldForm>,
) -> Out<Response> {
    let body = ChangeHold { expected_version: form.version, reason: form.reason };
    caller.write(|tx| lifecycle::release(tx, &case, &hold, &body, &key))?;
    Ok(redirect_with(format!("{}#ordenes", address(&case)), "Se levantó la orden"))
}

async fn hide(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<HideForm>,
) -> Out<Response> {
    let action = form.action;
    let change = SetQuarantine {
        action,
        expected_version: form.version,
        expected_event_id: form.last,
        reason_code: form.code,
    };
    caller.write(|tx| {
        let request = (action, change.expected_version, &change.expected_event_id);
        tx.once(&key, &format!("case.quarantine:{case}"), &request, || {
            quarantine::set(tx, &case, &change)
        })
    })?;
    let message = match action {
        Action::Quarantine => "El caso quedó oculto. Solo tú puedes encontrarlo aquí.",
        Action::Restore => "El caso vuelve a verse como estaba.",
    };
    Ok(redirect_with(format!("{}#ocultar", address(&case)), message))
}
