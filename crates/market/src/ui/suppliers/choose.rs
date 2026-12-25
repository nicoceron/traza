//! Companies a person picks from any list to compare them, or to verify one.

use serde::Deserialize;
use traza_cases::work::is_candidate;
use traza_db::Key;
use traza_kit::{Error, Identifier, Result, unchecked};
use traza_web::{
    Caller, Form, Html, Out, Response, Routes, html, redirect,
    ui::{self},
};
use url::form_urlencoded::Serializer;

use super::address::{Address, Purpose};
use crate::companies::{Company, known::recognise};

/// Form that the boxes of a table belong to, wherever they are on the page.
const FORM: &str = "comparar";
/// Companies that one comparison takes.
const MOST: usize = 10;

pub fn routes() -> Routes {
    Routes::new().form("/suppliers/comparar", compare)
}

/// What a person may do with the companies of a list.
pub struct Choosing {
    purpose: Option<Purpose>,
    chosen: Vec<Company>,
}

impl Choosing {
    pub async fn read(caller: &Caller, address: &Address) -> Result<Self> {
        let mut chosen: Vec<Company> = Vec::new();
        for id in address.empresa.iter().take(MOST) {
            let company = recognise(&caller.app, id).await?;
            if !chosen.iter().any(|known| known.nit == company.nit) {
                chosen.push(company);
            }
        }
        Ok(Self { purpose: address.para, chosen })
    }

    /// Whether the lists have a column with something to do for each company.
    pub fn verifies(&self) -> bool {
        self.purpose == Some(Purpose::Verify)
    }

    /// The first cell of a row: the company and the box that adds it to a comparison. Without a
    /// description in a directory there is nothing to compare.
    pub fn pick(&self, company: Option<&Company>, name: &str, inside: Html) -> Html {
        let taken = |company: &Company| self.chosen.iter().any(|known| known.nit == company.nit);
        html! {
            @match company {
                Some(company) if !self.verifies() && !taken(company) => {
                    div.option {
                        input type="checkbox" name="empresa" value=(company.candidate_id)
                            form=(FORM) aria-label=(format!("Elegir {name}"));
                        div { (inside) }
                    }
                }
                Some(company) if !self.verifies() && taken(company) => {
                    (inside) small { "Ya la elegiste" }
                }
                _ => (inside),
            }
        }
    }

    /// The button that starts to verify the company of a row. A company without a description
    /// has none, and `read` tells whether every directory could be asked for it.
    pub fn verify(&self, company: Option<&Company>, read: bool) -> Html {
        match company {
            Some(company) => ui::small_btn(&verify_href(&company.candidate_id), "Verificar"),
            None if read => html! { small { "No está en los directorios" } },
            None => html! { small { "No se pudo leer el directorio" } },
        }
    }

    /// The companies chosen until now and what to do with them.
    pub fn form(&self) -> Html {
        html! {
            section {
                h2 { "Comparar empresas" }
                p.muted { "Marca entre dos y diez. Puedes juntar empresas de varias búsquedas." }
                form.fields id=(FORM) method="post" action="/suppliers/comparar" {
                    input type="hidden" name="_key" value=(Key::random().as_str());
                    @if !self.chosen.is_empty() {
                        fieldset {
                            legend { "Ya elegiste" }
                            div.options {
                                @for company in &self.chosen {
                                    label.option {
                                        input type="checkbox" name="empresa" value=(company.candidate_id) checked;
                                        span { (company.name) }
                                    }
                                }
                            }
                        }
                    }
                    div.row {
                        button.btn.main type="submit" { "Comparar las marcadas" }
                        button.btn type="submit" name="seguir" value="true" { "Buscar más" }
                    }
                }
            }
        }
    }
}

/// Where a case about one company starts.
pub fn verify_href(candidate: &str) -> String {
    format!("/cases/nuevo?tipo=relationship&empresa={candidate}")
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Chosen {
    #[serde(default)]
    empresa: Vec<Identifier>,
    /// The person wants to look for more before comparing.
    #[serde(default)]
    seguir: bool,
}
unchecked!(Chosen);

async fn compare(caller: Caller, Form(_, form): Form<Chosen>) -> Out<Response> {
    caller.require("entity:read")?;
    let mut chosen: Vec<&str> = Vec::new();
    for id in &form.empresa {
        if is_candidate(id) && !chosen.contains(&id.as_str()) {
            chosen.push(id);
        }
    }
    let least = if form.seguir { 0 } else { 2 };
    if chosen.len() < least {
        return Err(Error::validation(None, "COMPARISON_TOO_SMALL").into());
    }
    if chosen.len() > MOST {
        return Err(Error::validation(None, "COMPARISON_TOO_LARGE").into());
    }
    let mut query = Serializer::new(String::new());
    let path = if form.seguir {
        query.append_pair("para", Purpose::Compare.as_str());
        "/suppliers"
    } else {
        caller.require("case:create")?;
        query.append_pair("tipo", "shortlist");
        "/cases/nuevo"
    };
    for id in chosen {
        query.append_pair("empresa", id);
    }
    Ok(redirect(format!("{path}?{}", query.finish())))
}
