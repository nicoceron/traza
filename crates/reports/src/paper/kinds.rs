//! The parts that only some cases have: a deal, suppliers, judgements with quotes, links
//! between companies and contracts that may be signed again.

use rust_decimal::Decimal;
use traza_cases::{
    assessment::{Assessment, Coverage},
    buyer::OpportunityEvidence,
    citation::{Bound, Citation},
    relationship::{Endpoint, EntityKind, RelationReview, Relationship},
    renewal::RenewalReview,
    ui::words,
    work::{Candidate, EvidenceKind, Quote, Shortlist, compare_quotes},
};
use traza_kit::{fmt, text, time};
use traza_web::{
    Html, html,
    ui::{self, Column, Line, cell, num},
};

use super::{Contents, Part, compose::Writer, lines, prose};

/// What kind of report this is, read from what it contains.
pub fn name(contents: &Contents) -> &'static str {
    let company = |kind| contents.evidence.iter().any(|item| item.kind == kind);
    if contents.suppliers.is_some() {
        "Informe de proveedores"
    } else if contents.deal.is_some() {
        "Informe de oportunidad"
    } else if company(EvidenceKind::Directory) || company(EvidenceKind::Screening) {
        "Informe de contraparte"
    } else {
        "Informe de mercado"
    }
}

/// Named texts, without the ones nobody wrote.
fn told<const N: usize>(rows: [(&'static str, &str); N]) -> Vec<(&'static str, Html)> {
    let rows = rows.into_iter().filter(|(_, text)| !text.trim().is_empty());
    rows.map(|(name, text)| (name, lines(text))).collect()
}

pub fn deal(sheet: &Writer) -> Option<Part> {
    let deal = sheet.contents.deal.as_ref()?;
    let mut facts = told([
        ("Por qué encaja", &deal.fit_reasons),
        ("Qué queda por fuera", &deal.exclusions),
        ("Por qué está ahí", &deal.rationale),
        ("Siguiente paso", &deal.next_action),
        ("Qué prueba el resultado", &deal.win_receipt),
    ]);
    if let Some(day) = deal.due_date {
        facts.push(("Para cuándo", html! { (time::date(day)) }));
    }
    Some(Part {
        name: "La oportunidad",
        body: html! { p { (words::stage(deal.status)) } (ui::facts_lines(facts)) },
    })
}

pub fn suppliers(sheet: &Writer) -> Option<Part> {
    let list = sheet.contents.suppliers.as_ref()?;
    let chosen = list.selected_id.as_deref().map(|id| supplier(sheet, list, id));
    Some(Part {
        name: "Proveedores",
        body: html! {
            p { (words::shortlist(list.status)) }
            @if let Some(name) = chosen { p { "Se eligió a " strong { (name) } "." } }
            (prose(&list.rationale))
            (quotes(sheet, list))
            @for item in &list.candidates { (candidate(sheet, list, item)) }
        },
    })
}

/// Name of a supplier, or its place in the list when who it is was covered.
fn supplier(sheet: &Writer, list: &Shortlist, id: &str) -> String {
    let place = list.candidates.iter().position(|item| item.evidence_id == *id);
    let covered = format!("Proveedor {} (nombre cubierto)", place.unwrap_or_default() + 1);
    sheet.contents.named(id, &covered)
}

fn amount(value: Decimal, currency: &str) -> String {
    if currency == "COP" { fmt::cop(value) } else { format!("{currency} {}", fmt::dec(value, 2)) }
}

fn quotes(sheet: &Writer, list: &Shortlist) -> Html {
    if list.candidates.iter().all(|item| item.quote.is_none()) {
        return html! { p { "Ningún proveedor tiene cotización registrada." } };
    }
    let day = sheet.contents.scope("as_of").and_then(|day| day.parse().ok());
    let compared = compare_quotes(list, day.unwrap_or_else(|| sheet.day()));
    let place = |id: &str| compared.ranking.iter().position(|row| *row.evidence_id == *id);
    let mut items: Vec<&Candidate> = list.candidates.iter().collect();
    items.sort_by_key(|item| place(&item.evidence_id).unwrap_or(usize::MAX));
    let unit = |quote: &Quote| amount(quote.total.0 / quote.quantity.0, &quote.currency);
    html! {
        (ui::table([Column::new("Proveedor"), Column::num("Total"), Column::num("Por unidad"), Column::new("Condiciones")])
            .rows(items.into_iter().map(|item| {
                let quote = item.quote.as_ref();
                vec![
                    cell(html! { strong { (supplier(sheet, list, &item.evidence_id)) } }),
                    num(quote.map(|quote| amount(quote.total.0, &quote.currency))),
                    num(quote.map(|quote| html! { (unit(quote)) small { "por " (quote.unit) } })),
                    cell(quote.map_or_else(|| html! { "Sin cotización" }, |quote| html! {
                        (quote.tax_basis) ". " (quote.delivery_basis)
                        @if text::fold(&quote.incoterm) != "no aplica" { ", " (quote.incoterm) }
                        "."
                        small { "Vigente hasta el " (time::date(quote.valid_until)) }
                    })),
                ]
            })))
        @if compared.comparable {
            p.source { "Todas usan la misma moneda, cantidad y condiciones. La primera es la de menor total." }
        } @else {
            p { "Estas cotizaciones no se pueden comparar entre sí." }
            ul { @for code in &compared.reasons { li { (words::quotes(code)) } } }
        }
    }
}

fn candidate(sheet: &Writer, list: &Shortlist, item: &Candidate) -> Html {
    let mut facts = told([
        ("Cómo se confirmó quién es", &item.identity_receipt),
        ("Qué puede hacer", &item.capability),
        ("Qué lo demuestra", &item.capability_receipt),
        ("Dónde opera", &item.operating_site),
    ]);
    if !item.certificate_scope.is_empty() {
        facts.push(("Certificado", html! {
            (item.certificate_scope)
            small { "A nombre de " (item.certificate_holder)
                @if let Some(day) = item.certificate_expiry { ". Vence el " (time::date(day)) } }
        }));
    }
    facts.extend(told([("Entregas anteriores", &item.delivery_evidence)]));
    if let Some(quote) = &item.quote {
        facts.push(("Cotización", html! {
            (fmt::dec(quote.quantity.0, 2)) " " (quote.unit) " por " (amount(quote.total.0, &quote.currency))
            small { "Del " (time::date(quote.quoted_on)) ". Soporte. " (quote.receipt) }
        }));
    }
    html! {
        h3 { (supplier(sheet, list, &item.evidence_id)) }
        p { (words::identity(item.identity)) }
        @if facts.is_empty() { p { "No hay nada más registrado sobre este proveedor." } }
        @else { (ui::facts_lines(facts)) }
    }
}

pub fn assessments(sheet: &Writer) -> Option<Part> {
    let items = sheet.contents.assessments.as_ref().filter(|items| !items.is_empty())?;
    Some(Part {
        name: "Evaluaciones con citas",
        body: html! { @for item in items { (assessment(sheet, item)) } },
    })
}

fn assessment(sheet: &Writer, item: &Assessment) -> Html {
    let line = match item.conclusion {
        traza_cases::assessment::Conclusion::Supported => Line::Verified,
        traza_cases::assessment::Conclusion::Contradicted => Line::Excluded,
        traza_cases::assessment::Conclusion::Unknown => Line::Missing,
    };
    html! {
        h3 { (item.requirement) }
        p { (ui::line_with(line, item.conclusion.label())) }
        (prose(&item.rationale))
        @for bound in &item.citations { (quoted(sheet.contents, bound)) }
        @if let Some(certificate) = &item.certificate {
            (ui::table(["Dato", "Lo que pide el caso", "Lo que dice", "Alcance"])
                .caption(format!("{}, emitido por {}", certificate.document_kind.label(), certificate.issuer))
                .rows(certificate.dimensions().map(|(name, side)| {
                    let line = match side.coverage {
                        Coverage::Within => Line::Verified,
                        Coverage::Outside => Line::Excluded,
                        Coverage::Unknown => Line::Missing,
                    };
                    vec![cell(name), cell(&*side.target), cell(&*side.observed), cell(ui::line_with(line, side.coverage.label()))]
                })))
            @if let (Some(from), Some(until)) = (certificate.valid_from, certificate.valid_until) {
                p.source { "Vigente del " (time::date(from)) " al " (time::date(until)) }
            }
        }
        p.source { "Evaluó " (sheet.person(&item.assessed_by)) ", el " (time::date(item.assessed_at.local_date())) }
    }
}

/// The exact words of a public record. A quote from a document of the case only says where it
/// is, because that document can be withdrawn and a report cannot.
fn quoted(contents: &Contents, bound: &Bound) -> Html {
    let text = match &bound.selection {
        Citation::Source(text) => contents
            .proof(&text.evidence_id)
            .and_then(|item| OpportunityEvidence::read(item).ok())
            .and_then(|saved| saved.snapshot.row(&text.observation_id).cloned())
            .map(|row| {
                row.description
                    .chars()
                    .skip(text.start)
                    .take(text.end - text.start)
                    .collect::<String>()
            }),
        Citation::Document(_) => None,
    };
    html! {
        @match text {
            Some(text) => blockquote { (text) },
            None => p.source {
                "Cita de un documento del caso"
                @if let Some(place) = &bound.locator { ", página " (place.page_number) }
                ". El texto se lee en Traza."
            },
        }
    }
}

pub fn relations(sheet: &Writer) -> Option<Part> {
    let items = sheet.contents.relations.as_ref().filter(|items| !items.is_empty())?;
    Some(Part {
        name: "Relaciones",
        body: html! {
            p { "Son afirmaciones del equipo dentro del caso, con un documento que las apoya. No son hechos públicos." }
            @for item in items { (relation(sheet, item)) }
        },
    })
}

fn relation(sheet: &Writer, item: &Relationship) -> Html {
    let open = |day: Option<chrono::NaiveDate>| day.map_or_else(|| "sin dato".into(), time::date);
    html! {
        h3 { (side(sheet, &item.terms.source)) " " (item.terms.relation.label().to_lowercase()) " " (side(sheet, &item.terms.target)) }
        p { (words::relation(item.review)) }
        (prose(&item.rationale))
        (prose(&item.review_reason))
        p.source {
            "A " (time::date(item.terms.as_of)) ". Desde " (open(item.terms.valid_from)) ", hasta " (open(item.terms.valid_to)) ". "
            "Registró " (sheet.person(&item.updated_by))
            @if let Some(id) = item.reviewed_by.as_ref().filter(|_| item.review != RelationReview::Proposed) { ". Revisó " (sheet.person(id)) }
            "."
        }
    }
}

/// One end of a link. Names read in a document stay in the case.
fn side(sheet: &Writer, end: &Endpoint) -> String {
    match end {
        Endpoint::Directory { evidence_id, .. } => {
            sheet.contents.named(evidence_id, "Una empresa (nombre cubierto)")
        }
        Endpoint::Document { entity_kind, .. } => match entity_kind {
            EntityKind::Company => "una empresa que nombra un documento",
            EntityKind::Site => "una sede que nombra un documento",
            EntityKind::Project => "un proyecto que nombra un documento",
            EntityKind::Brand => "una marca que nombra un documento",
        }
        .into(),
    }
}

pub fn renewals(sheet: &Writer) -> Option<Part> {
    let items = sheet.contents.renewals.as_ref().filter(|items| !items.is_empty())?;
    Some(Part {
        name: "Contratos que podrían repetirse",
        body: html! {
            p { "Son hipótesis para planear. Ninguna entidad ha anunciado que vuelva a contratar." }
            @for item in items { (renewal(item)) }
        },
    })
}

fn renewal(item: &RenewalReview) -> Html {
    let preview = &item.preview;
    let (row, answer) = (&preview.proof.row, &preview.evaluation);
    let day = |day: Option<chrono::NaiveDate>| day.map_or_else(|| "Sin dato".into(), time::date);
    html! {
        h3 { (row.buyer_name) }
        p { (row.description) }
        p { (ui::line_with(Line::Inferred, answer.outcome.label())) }
        p { (answer.reason.label()) ". " (item.rationale) }
        (ui::facts([
            ("Contrato", html! { (row.record_id) }),
            ("Firmado", html! { (day(answer.signature_calendar_date)) }),
            ("Termina", html! { (day(answer.end_calendar_date)) }),
            ("Se planeó para", html! { (time::date(preview.request.planning_date)) small { "Con " (fmt::int(preview.request.horizon_days)) " días de margen" } }),
        ]))
    }
}
