//! Keeps in a case what a contract looks like today.

use serde::Deserialize;
use traza_access::plan::{self, Product};
use traza_cases::{
    folder::{self, AddNote, Proof, ProofKind},
    ui::{back, offered},
};
use traza_kit::{Error, Identifier, Result, Str, fmt, text::excerpt, time, unchecked};
use traza_net::Evidence;
use traza_web::{
    Caller, Form, Html, Out, Path, Response, html,
    ui::{self},
};

use super::{Found, href, number, read};
use crate::{
    life::{self, One},
    portal,
    ui::parts::explained,
};

/// Days of the story that a note tells.
const TOLD: usize = 40;

/// What can be done with the contract.
pub fn orders(caller: &Caller, one: &One) -> Result<Html> {
    let cases = if caller.can("case:write") { offered(caller)? } else { Vec::new() };
    let named: Vec<_> = cases.into_iter().map(|one| (one.case_id, one.name)).collect();
    if named.is_empty() {
        return Ok(html! {});
    }
    let action = format!("{}/caso", href(&one.contract.id));
    Ok(html! {
        div.row { (ui::button_dialog("guardar", "Guardar en un caso", "")) }
        (ui::dialog("guardar", "Guardar en un caso", ui::form(&action, html! {
            (ui::select("caso", "Caso", ui::choices(named))
                .hint("Queda como una nota con lo que SECOP II dice hoy."))
            (ui::submit("Guardar"))
        })))
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Kept {
    caso: Identifier,
}
unchecked!(Kept);

pub async fn keep(
    caller: Caller,
    Path(id): Path<String>,
    Form(key, form): Form<Kept>,
) -> Out<Response> {
    caller.require("entity:read")?;
    caller.read(|tx| plan::product(tx, Product::Contract))?;
    let id = number(&id);
    let one = read(&caller.app, &id).await.map_err(explained)?;
    let one = one.filter(|one| !one.contract.supplier.person).ok_or_else(|| {
        Error::missing("CONTRACT_NOT_FOUND", "SECOP II no publica un contrato con ese número.")
    })?;
    let found = Found::read(&caller.app, &id).await;
    let read = std::iter::once(&one.evidence).chain(found.evidence());
    let evidence = read.map(|read| proof(&one, read)).collect::<Result<Vec<_>>>()?;
    let note = AddNote { body: Str::clip(told(&one, &found)), evidence };
    let case =
        caller.write(|tx| folder::add_note(tx, &form.caso, &note, &key, Some("contract")))?;
    Ok(back(&case.case_id, "", "El contrato quedó como una nota"))
}

/// The page in plain text, because the source can change tomorrow.
fn told(one: &One, found: &Found) -> String {
    let contract = &one.contract;
    let reference = one.facts.reference.as_deref().unwrap_or(&contract.id);
    let mut lines = vec![
        format!("Contrato {reference} de {} con {}", contract.buyer.name, contract.supplier.name),
        excerpt(one.facts.object.as_deref().unwrap_or(&contract.object), 600),
        String::new(),
        format!("Número en SECOP II: {}", contract.id),
    ];
    if let Some(value) = contract.value {
        let paid = contract.paid.map(|paid| format!(", pagado {}", fmt::cop(paid)));
        lines.push(format!("Valor {}{}", fmt::cop(value), paid.unwrap_or_default()));
    }
    let events = life::story(one, &found.parts(&contract.id));
    if !events.is_empty() {
        lines.extend([String::new(), "Qué ha pasado".into()]);
        for event in events.iter().rev().take(TOLD).rev() {
            let detail = event.detail.as_ref().map(|text| format!(". {text}")).unwrap_or_default();
            lines.push(format!("{}: {}{detail}", time::date(event.on), event.title));
        }
    }
    if let Some(url) = &contract.url {
        lines.extend([String::new(), url.clone()]);
    }
    lines.join("\n")
}

/// Which reading of which table supports the note.
fn proof(one: &One, read: &Evidence) -> Result<Proof> {
    let text = |text: String| Str::new(text).map_err(Error::internal);
    let id = &one.contract.id;
    Ok(Proof {
        evidence_id: text(format!("{}:{id}", read.dataset))?,
        evidence_type: ProofKind::Query,
        object_id: id.clone(),
        source_revision_id: Some(text(read.sha256.clone())?),
        label: portal::name(&read.dataset).to_owned(),
        access_class: "PUBLIC".into(),
        as_of: Some(read.fetched_at),
        uri: Some(portal::page(&read.dataset)),
    })
}
