//! Suppliers side by side: who they are, what they can do and what they quoted.

use chrono::NaiveDate;
use rust_decimal::Decimal;
use serde::Deserialize;
use traza_kit::{Error, Identifier, Note, Str, Text, fmt, time, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Page, Path, Response, Routes, html, options,
    ui::{self, Choice, Column, Tone, cell, num},
};

use super::{Sheet, back, desk::Desk, words};
use crate::{
    Cases,
    work::{
        Amount, Candidate, Content, Identity, Quote, QuoteComparison, Shortlist, ShortlistStatus,
        compare_quotes,
    },
};

pub(super) fn routes() -> Routes {
    Routes::new()
        .page("/cases/{case}/shortlist", shortlist)
        .form("/cases/{case}/shortlist", choose)
        .form("/cases/{case}/shortlist/{candidate}", describe)
        .form("/cases/{case}/shortlist/{candidate}/cotizacion", quote)
}

fn unlisted() -> Error {
    Error::missing("SHORTLIST_NOT_FOUND", "Este caso no compara proveedores.")
}

async fn shortlist(caller: Caller, Path(case): Path<String>) -> Out<Page> {
    let desk = Desk::load(&caller, &case)?;
    let list = desk.work.content.shortlist.as_ref().ok_or_else(unlisted)?;
    let edits = caller.can("case:write");
    let compared = compare_quotes(list, desk.work.content.scope.as_of);
    Ok(desk.page(html! {
        div.split {
            div.stack {
                (quotes(&desk, list, &compared))
                @for candidate in &list.candidates { (supplier(&desk, candidate, edits)) }
            }
            aside.stack { (selection(&desk, list, edits)) }
        }
    }))
}

fn name(sheet: &Sheet, id: &str) -> String {
    sheet.work.evidence(id).map_or_else(|| id.to_owned(), |item| item.title())
}

/// The supplier that was chosen, if anyone was.
pub(super) fn chosen(sheet: &Sheet) -> Option<String> {
    let list = sheet.work.content.shortlist.as_ref()?;
    list.selected_id.as_deref().map(|id| name(sheet, id))
}

fn amount(value: Decimal, currency: &str) -> String {
    if currency == "COP" { fmt::cop(value) } else { format!("{currency} {}", fmt::dec(value, 2)) }
}

/// What keeps the quotes from being compared and where each thing is solved.
fn gaps(sheet: &Sheet, list: &Shortlist, compared: &QuoteComparison) -> Vec<(String, String)> {
    let as_of = sheet.work.content.scope.as_of;
    let mut found = Vec::new();
    for item in &list.candidates {
        let lacks = match &item.quote {
            None => "Falta la cotización de",
            Some(quote) if (quote.quoted_on..=quote.valid_until).contains(&as_of) => continue,
            Some(_) => "En la fecha del análisis no está vigente la cotización de",
        };
        let place = sheet.href(&format!("shortlist#{}", item.evidence_id));
        found.push((format!("{lacks} {}", name(sheet, &item.evidence_id)), place));
    }
    // How quotes match only matters from the second one on.
    let several = list.candidates.iter().filter(|item| item.quote.is_some()).count() > 1;
    for code in &compared.reasons {
        if *code == "AT_LEAST_TWO_QUOTES_REQUIRED" || *code == "QUOTE_BASES_INCOMPATIBLE" && several
        {
            found.push((words::quotes(code).into(), sheet.href("shortlist#cotizaciones")));
        }
    }
    found
}

/// What a comparison needs next, until someone chooses a supplier.
pub(super) fn next(sheet: &Sheet) -> Vec<(String, String)> {
    let content = &sheet.work.content;
    let Some(list) = content.shortlist.as_ref() else { return Vec::new() };
    if list.selected_id.is_some() || list.status == ShortlistStatus::Closed {
        return Vec::new();
    }
    let compared = compare_quotes(list, content.scope.as_of);
    if compared.comparable {
        return vec![("Elige un proveedor".into(), sheet.href("shortlist#seleccion"))];
    }
    gaps(sheet, list, &compared)
}

fn quotes(sheet: &Sheet, list: &Shortlist, compared: &QuoteComparison) -> Html {
    let columns = [
        Column::new("Proveedor"),
        Column::num("Total"),
        Column::num("Por unidad"),
        Column::new("Entrega"),
        Column::fit("Vigente hasta"),
    ];
    let mut candidates: Vec<&Candidate> = list.candidates.iter().collect();
    let rank = |id: &str| compared.ranking.iter().position(|row| *row.evidence_id == *id);
    candidates.sort_by_key(|item| rank(&item.evidence_id).unwrap_or(usize::MAX));
    html! {
        section id="cotizaciones" {
            h2 { "Cotizaciones" }
            @if compared.comparable {
                p { "Todas usan la misma moneda, cantidad y condiciones. La primera es la de menor total." }
            } @else {
                (ui::note(Tone::Info, "Todavía no se pueden comparar", html! {
                    ul { @for (text, place) in gaps(sheet, list, compared) { li { a href=(place) { (text) } } } }
                }))
            }
            (ui::table(columns).label("Cotizaciones").rows(candidates.into_iter().map(|item| {
                let quote = item.quote.as_ref();
                vec![
                    cell(html! { a href={ "#" (item.evidence_id) } { (name(sheet, &item.evidence_id)) } }),
                    num(quote.map(|q| amount(q.total.0, &q.currency))),
                    num(quote.map(|q| html! { (amount(q.total.0 / q.quantity.0, &q.currency)) small { "por " (q.unit) } })),
                    cell(quote.map_or_else(String::new, |q| format!("{}, {}", q.delivery_basis, q.incoterm))),
                    cell(quote.map_or_else(|| "Sin cotización".to_owned(), |q| time::date(q.valid_until))),
                ]
            })))
        }
    }
}

fn supplier(desk: &Desk, item: &Candidate, edits: bool) -> Html {
    let text = |value: &str| {
        let value = value.to_owned();
        html! { @if value.is_empty() { span.muted { "Sin dato" } } @else { (value) } }
    };
    let path = format!("shortlist/{}", item.evidence_id);
    let title = name(desk, &item.evidence_id);
    html! {
        section id=(item.evidence_id) {
            h2 { (title) }
            (words::identity(item.identity))
            (ui::facts_lines([
                ("Cómo se confirmó", text(&item.identity_receipt)),
                ("Qué puede hacer", text(&item.capability)),
                ("Dónde opera", text(&item.operating_site)),
                ("Certificado", html! {
                    @if item.certificate_scope.is_empty() { span.muted { "Sin certificado registrado" } }
                    @else { (item.certificate_scope) small { "A nombre de " (item.certificate_holder)
                        @if let Some(day) = item.certificate_expiry { ", vence el " (time::date(day)) } } }
                }),
                ("Entregas anteriores", text(&item.delivery_evidence)),
                ("Qué falta saber", text(&item.unknowns)),
            ]))
            @if edits {
                (ui::more("Editar lo que se sabe", desk.long_form(&path, &format!("Lo que se sabe de {title}"), html! {
                    (ui::select("identity", "Identidad", options!(Identity)).value(item.identity))
                    (ui::textarea("identity_receipt", "Cómo la confirmaste").value(&item.identity_receipt).max(4000).optional())
                    (ui::textarea("capability", "Qué puede hacer").value(&item.capability).max(4000).optional())
                    (ui::textarea("capability_receipt", "Qué lo demuestra").value(&item.capability_receipt).max(4000).optional())
                    (ui::text("operating_site", "Dónde opera").value(&item.operating_site).max(500).optional())
                    (ui::text("certificate_scope", "Qué cubre su certificado").value(&item.certificate_scope).max(1000).optional())
                    (ui::text("certificate_holder", "A nombre de quién está").value(&item.certificate_holder).max(300).optional())
                    (ui::date("certificate_expiry", "Cuándo vence el certificado").maybe(item.certificate_expiry).optional())
                    (ui::textarea("certificate_receipt", "Dónde está el certificado").value(&item.certificate_receipt).max(4000).optional())
                    (ui::textarea("delivery_evidence", "Entregas anteriores").value(&item.delivery_evidence).max(4000).optional())
                    (ui::textarea("unknowns", "Qué falta saber").value(&item.unknowns).max(4000).optional())
                    (ui::submit("Guardar"))
                })))
                (ui::more(if item.quote.is_some() { "Cambiar la cotización" } else { "Registrar la cotización" }, desk.long_form(&format!("{path}/cotizacion"), &format!("La cotización de {title}"), quote_fields(item.quote.as_ref()))))
            }
        }
    }
}

fn quote_fields(quote: Option<&Quote>) -> Html {
    let text = |pick: fn(&Quote) -> String| quote.map(pick).unwrap_or_default();
    html! {
        p.muted { "Registra lo que respondió el proveedor. Traza no busca ni estima precios." }
        (ui::text("total", "Total").value(text(|q| q.total.0.to_string())).hint("Usa punto para los decimales."))
        (ui::text("currency", "Moneda").value(quote.map_or("COP".into(), |q| q.currency.to_string())).max(3).pattern("[A-Z]{3}"))
        (ui::text("quantity", "Cantidad").value(text(|q| q.quantity.0.to_string())))
        (ui::text("unit", "Unidad").value(text(|q| q.unit.to_string())).max(80).placeholder("Resma"))
        (ui::text("tax_basis", "Impuestos").value(text(|q| q.tax_basis.to_string())).max(200).placeholder("IVA incluido"))
        (ui::text("delivery_basis", "Entrega").value(text(|q| q.delivery_basis.to_string())).max(300).placeholder("Puesto en la sede de Bogotá"))
        (ui::text("incoterm", "Término de entrega").value(text(|q| q.incoterm.to_string())).max(80).placeholder("DDP o entrega nacional"))
        (ui::date("quoted_on", "Fecha de la cotización").maybe(quote.map(|q| q.quoted_on)))
        (ui::date("valid_until", "Vigente hasta").maybe(quote.map(|q| q.valid_until)))
        (ui::textarea("receipt", "Dónde está la cotización").value(text(|q| q.receipt.to_string())).max(1000))
        (ui::submit("Guardar cotización"))
    }
}

fn selection(desk: &Desk, list: &Shortlist, edits: bool) -> Html {
    let choices: Vec<_> = list
        .candidates
        .iter()
        .map(|item| Choice::new(&*item.evidence_id, name(desk, &item.evidence_id)))
        .collect();
    html! {
        section id="seleccion" {
            h2 { "Selección" }
            (words::shortlist(list.status))
            @if let Some(id) = &list.selected_id { p { strong { (name(desk, id)) } } }
            @if !list.rationale.is_empty() { p { (list.rationale) } }
        }
        @if edits {
            (ui::more("Cambiar la selección", desk.long_form("shortlist", "La selección del proveedor", html! {
                (ui::select("selected", "Proveedor elegido", choices).placeholder("Ninguno").maybe(list.selected_id.as_ref()).optional())
                (ui::textarea("rationale", "Por qué").value(&list.rationale).max(4000).optional()
                    .hint("Obligatorio para elegir a alguien o cerrar la comparación."))
                (ui::select("status", "La comparación está", options!(ShortlistStatus)).value(list.status)
                    .hint("Cambia sola cuando eliges un proveedor."))
                (ui::submit("Guardar"))
            })))
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Describe {
    revision: i64,
    identity: Identity,
    #[serde(default)]
    identity_receipt: Note,
    #[serde(default)]
    capability: Note,
    #[serde(default)]
    capability_receipt: Note,
    #[serde(default)]
    operating_site: Str<0, 500>,
    #[serde(default)]
    certificate_scope: Str<0, 1000>,
    #[serde(default)]
    certificate_holder: Str<0, 300>,
    certificate_expiry: Option<NaiveDate>,
    #[serde(default)]
    certificate_receipt: Note,
    #[serde(default)]
    delivery_evidence: Note,
    #[serde(default)]
    unknowns: Note,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct NewQuote {
    revision: i64,
    total: Amount,
    currency: Str<3, 3>,
    quantity: Amount,
    unit: Str<1, 80>,
    tax_basis: Str<1, 200>,
    delivery_basis: Str<1, 300>,
    incoterm: Str<1, 80>,
    quoted_on: NaiveDate,
    valid_until: NaiveDate,
    receipt: Text,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    revision: i64,
    status: ShortlistStatus,
    selected: Option<Identifier>,
    #[serde(default)]
    rationale: Note,
}
unchecked!(Describe, NewQuote, Chosen);

impl Chosen {
    /// Choosing a supplier moves the comparison, and so does letting go of the one it had,
    /// unless the person also said how it is left.
    fn leaves(&self, list: &Shortlist, as_of: NaiveDate) -> ShortlistStatus {
        if self.status != list.status || self.selected == list.selected_id {
            return self.status;
        }
        match self.selected {
            Some(_) => ShortlistStatus::Selected,
            None if self.status != ShortlistStatus::Selected => self.status,
            None if compare_quotes(list, as_of).comparable => ShortlistStatus::Comparable,
            None => ShortlistStatus::Draft,
        }
    }
}

fn find<'a>(content: &'a mut Content, id: &str) -> traza_kit::Result<&'a mut Candidate> {
    let list = content.shortlist.as_mut().ok_or_else(unlisted)?;
    let mut candidates = list.candidates.as_mut_slice().iter_mut();
    candidates.find(|item| *item.evidence_id == *id).ok_or_else(|| {
        Error::missing("CANDIDATE_NOT_FOUND", "Ese proveedor ya no está en la comparación.")
    })
}

async fn describe(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<Describe>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let item = find(content, &id)?;
            item.identity = form.identity;
            item.identity_receipt = form.identity_receipt;
            item.capability = form.capability;
            item.capability_receipt = form.capability_receipt;
            item.operating_site = form.operating_site;
            item.certificate_scope = form.certificate_scope;
            item.certificate_holder = form.certificate_holder;
            item.certificate_expiry = form.certificate_expiry;
            item.certificate_receipt = form.certificate_receipt;
            item.delivery_evidence = form.delivery_evidence;
            item.unknowns = form.unknowns;
            Ok(())
        })
    })?;
    Ok(back(&case, &format!("shortlist#{id}"), "Proveedor actualizado"))
}

async fn quote(
    caller: Caller,
    Path((case, id)): Path<(String, String)>,
    Form(key, form): Form<NewQuote>,
) -> Out<Response> {
    let quote = Quote {
        origin: Str::clip("customer_record"),
        receipt: form.receipt,
        currency: form.currency,
        quantity: form.quantity,
        unit: form.unit,
        total: form.total,
        tax_basis: form.tax_basis,
        delivery_basis: form.delivery_basis,
        incoterm: form.incoterm,
        quoted_on: form.quoted_on,
        valid_until: form.valid_until,
    };
    traza_kit::Check::check(&quote)?;
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            find(content, &id)?.quote = Some(quote);
            Ok(())
        })
    })?;
    Ok(back(&case, "shortlist#cotizaciones", "Cotización guardada"))
}

async fn choose(
    caller: Caller,
    Path(case): Path<String>,
    Form(key, form): Form<Chosen>,
) -> Out<Response> {
    caller.write(|tx| {
        caller.get::<Cases>().edit(tx, &case, form.revision, &key, |_, content| {
            let as_of = content.scope.as_of;
            let list = content.shortlist.as_mut().ok_or_else(unlisted)?;
            list.status = form.leaves(list, as_of);
            list.selected_id = form.selected;
            list.rationale = form.rationale;
            traza_kit::Check::check(&*list).map_err(Into::into)
        })
    })?;
    Ok(back(&case, "shortlist#seleccion", "Selección guardada"))
}
