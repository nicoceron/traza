//! The companies that the public directories have under a name or a number.

use std::collections::HashSet;

use traza_kit::{At, Result, digest, nit, text::together};
use traza_market::companies::{
    Company, Directory,
    known::look,
    search::{Asked, Match},
};
use traza_web::App;

use super::{Claim, size};
use crate::{
    observe::{Draft, Entity, EntityKind, Fact, Kind, Locator},
    run::turn::Outcome,
};

pub async fn read(app: &App, claim: &Claim) -> Result<Outcome> {
    let query = claim.text("query")?;
    let answer = look(app, &Asked::parse(query)?).await?;
    let matches: Vec<&Match> = answer.matches.iter().take(claim.room()).collect();
    let companies: Vec<&Company> = matches.iter().map(|found| &found.company).collect();
    let numbers: HashSet<&str> = companies.iter().map(|one| one.nit.as_str()).collect();
    let failed: Vec<&str> = answer.failures().map(|(directory, _)| directory.spoken()).collect();
    let read: Vec<Directory> = answer
        .readings
        .iter()
        .filter_map(|(directory, read)| read.is_ok().then_some(*directory))
        .collect();
    let truncated = answer.cut || answer.matches.len() > matches.len();
    let looked = answer.readings.iter().filter_map(|(_, read)| read.as_ref().ok());
    let sample = looked.clone().any(|reading| reading.sample);
    let at = looked.map(|reading| reading.evidence.fetched_at).max().unwrap_or_else(At::now);
    let shown = match &answer.asked {
        Asked::Nit(base) => nit::display(base),
        Asked::Name(name) => name.clone(),
    };
    let first = Draft::new(
        Kind::DirectorySearch,
        &format!("Búsqueda de {shown} en los directorios públicos"),
        Locator::new("company-directory", &revision(&companies), at, "query")
            .content(&companies.iter().map(|one| &one.candidate_id).collect::<Vec<_>>()),
    )
    .facts([
        Fact::text("query", "Lo que se buscó", Some(&shown)),
        Fact::number("company_count", "Empresas que coinciden", Some(numbers.len()), ""),
        Fact::number("candidate_count", "Registros que coinciden", Some(matches.len()), ""),
        Fact::flag("truncated", "Había más", truncated),
        Fact::flag("partial", "Faltó algún directorio", !failed.is_empty()),
        Fact::flag("ambiguous", "Hay más de una posible", numbers.len() > 1),
        Fact::text("sources_loaded", "Directorios leídos", Some(listed(&read))),
        Fact::text("not_loaded", "Directorios que no respondieron", Some(together(&failed, "y"))),
    ])
    .limits(claim.capability.limitations())
    .sample(sample);
    let drafts: Vec<Draft> =
        std::iter::once(first).chain(matches.iter().map(|found| company(found))).collect();
    let gap = if failed.is_empty() {
        truncated.then_some("RESULT_TRUNCATED")
    } else {
        Some("SOURCE_PARTIAL")
    };
    let bytes = size(&companies);
    Ok(Outcome::found(drafts, gap).read(0, answer.scanned, bytes))
}

fn listed(directories: &[Directory]) -> String {
    together(&directories.iter().map(|one| one.spoken()).collect::<Vec<_>>(), "y")
}

/// Versions of the directories that the companies were read from.
fn revision(companies: &[&Company]) -> String {
    let mut seen: Vec<&str> = companies.iter().map(|one| one.revision.as_str()).collect();
    seen.sort_unstable();
    seen.dedup();
    seen.join(", ")
}

fn company(found: &Match) -> Draft {
    let company = &found.company;
    let method = match found.rank.kind {
        "exact_nit" | "exact_name" => found.rank.kind,
        _ => "token_prefix",
    };
    let checked =
        company.check_digit.map_or("not_declared_by_source", |_| "source_declared_checksum_valid");
    let profile = &company.profile;
    let years = match company.years.as_slice() {
        [] => None,
        [year] => Some(year.to_string()),
        [first, .., last] => Some(format!("{first} a {last}")),
    };
    let revision = &company.revision;
    let locator = Locator::new(
        company.directory.as_str(),
        revision,
        company.observed_at,
        &company.candidate_id,
    )
    .url(company.directory.page())
    .content(&digest(company));
    let mut draft = Draft::new(Kind::Candidate, &company.name, locator)
        .facts([
            Fact::text("match_method", "Por qué aparece", Some(method)),
            Fact::text("place", "Dónde está", company.town()),
            Fact::text("chamber", "Cámara de comercio", profile.chamber.as_ref()),
            Fact::text("registration_status", "Estado en el registro", profile.status.as_ref()),
            Fact::date("registered_on", "Fecha de matrícula", profile.registered_on),
            Fact::text("legal_form", "Tipo de sociedad", profile.legal_form.as_ref()),
            Fact::text("source_years", "Años en el directorio", years),
            Fact::number("observation_count", "Registros con ese NIT", Some(company.rows), ""),
            Fact::flag(
                "literal_name_conflict",
                "Aparece con otros nombres",
                !company.other_names.is_empty(),
            ),
            Fact::text("other_names", "Otros nombres", Some(company.other_names.join(", "))),
            Fact::text("check_digit_status", "Dígito de verificación", Some(checked)),
            Fact::text("source_ids", "Directorio", Some(company.directory.label())),
        ])
        .limits(["Es lo que dice el directorio. No prueba que siga activa ni que pueda cumplir."])
        .sample(company.sample);
    draft.entity = Some(Entity {
        kind: EntityKind::Company,
        label: company.name.clone(),
        key: company.candidate_id.clone(),
        identifier: Some(nit::display(&company.nit)),
        identifier_scheme: Some("NIT".into()),
    });
    draft
}
