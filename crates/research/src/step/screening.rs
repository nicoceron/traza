//! What the official lists say about a company. A list that could not be read is kept as such,
//! because it never means that the company is not in it.

use traza_db::Actor;
use traza_kit::{At, Error, Result, digest, error::explain};
use traza_market::{
    Subject,
    companies::{Company, known::look, search::Asked},
    lists::{Answer, Hit, State},
    screen,
};
use traza_web::App;

use super::Ask;
use crate::{
    observe::{Draft, Entity, EntityKind, Fact, Kind, Locator},
    run::turn::Outcome,
};

pub async fn read(app: &App, actor: &Actor, ask: &Ask) -> Result<Outcome> {
    let subject = subject(app, ask).await?;
    let screened = screen(app, actor, &subject).await?;
    let asked: Vec<&Answer> =
        screened.lists.iter().filter(|answer| answer.state != State::Other).collect();
    let unread = asked.iter().filter(|answer| answer.state == State::Unread).count();
    if unread == asked.len() {
        let why = asked.iter().find_map(|answer| answer.trouble.as_ref());
        return Ok(Outcome::failed(why.map_or("SOURCE_UNAVAILABLE", |why| why.code.as_str())));
    }
    let with_hits = asked.iter().filter(|answer| !answer.hits.is_empty()).count().max(1);
    let each = ask.limits.max_rows.saturating_sub(asked.len()) / with_hits;
    let mut drafts = Vec::new();
    let (mut calls, mut bytes, mut rows, mut cut) = (0, 0, 0, false);
    for answer in &asked {
        let whole = answer.hits.len() <= each;
        cut |= answer.cut || !whole;
        rows += answer.records as usize;
        if answer.fetched {
            calls += 1;
            bytes += answer.parts.iter().map(|part| part.bytes as usize).sum::<usize>();
        }
        drafts.push(checked(answer, &subject));
        let hits = answer.hits.iter().take(each);
        drafts.extend(hits.map(|hit| found(answer, hit)));
    }
    let incomplete = asked.iter().any(|a| matches!(a.state, State::Unread | State::Partial));
    let gap = if incomplete { Some("SOURCE_PARTIAL") } else { cut.then_some("RESULT_TRUNCATED") };
    // A list may come in several files. What is counted against the plan is the lists.
    let calls = calls.min(ask.limits.max_source_calls as usize);
    let bytes = bytes.min(ask.limits.max_bytes as usize);
    Ok(Outcome::found(drafts, gap).read(calls, rows, bytes))
}

/// Whom to look for. With a number, the directories say every name the company has had.
async fn subject(app: &App, ask: &Ask) -> Result<Subject> {
    let (name, nit) = (ask.maybe("name"), ask.maybe("nit"));
    if let Some(nit) = nit {
        let known = look(app, &Asked::Nit(nit.to_owned())).await;
        let companies: Vec<Company> = known
            .map(|answer| answer.matches.into_iter().map(|found| found.company).collect())
            .unwrap_or_default();
        if let Some(mut subject) = Subject::company(&companies) {
            if let Some(name) = name.filter(|name| *name != subject.name) {
                subject.other_names.push(name.to_owned());
            }
            return Ok(subject);
        }
    }
    let name = name.ok_or_else(|| {
        Error::invalid(
            "INVESTIGATION_NAME_UNKNOWN",
            "Ningún directorio dice cómo se llama esa empresa. Escribe también su nombre.",
        )
    })?;
    Subject::parse(name, nit)
}

fn locator(answer: &Answer, record: &str) -> Locator {
    let part = answer.parts.first();
    let revision = match (&answer.published, part) {
        _ if answer.state == State::Unread => "sin-lectura",
        (Some(published), _) => published,
        (None, Some(part)) => &part.sha256,
        (None, None) => "sin-version",
    };
    let at = answer.read_at.unwrap_or_else(At::now);
    let mut locator = Locator::new(answer.list.id, revision, at, record).url(answer.list.page);
    locator.content_sha256 = part.map(|part| part.kept_sha256.clone());
    locator
}

fn checked(answer: &Answer, subject: &Subject) -> Draft {
    let status = match answer.state {
        State::Found => "matched",
        State::Clear => "no_name_candidate",
        State::Partial => "partial",
        State::Unread | State::Other => "unavailable",
    };
    let read = answer.state != State::Unread;
    let gaps: Vec<&str> = answer.gaps.iter().filter_map(|code| explain(code)).collect();
    let trouble = answer.trouble.as_ref().map(|trouble| trouble.message.as_str());
    Draft::new(Kind::ListCheck, answer.list.name(), locator(answer, answer.means))
        .facts([
            Fact::text("status", "Resultado", Some(status)),
            Fact::text("subject", "A quién se buscó", Some(&subject.name)),
            Fact::number(
                "candidate_count",
                "Registros por revisar",
                read.then_some(answer.hits.len()),
                "",
            ),
            Fact::number(
                "primary_checked",
                "Registros que tiene la lista",
                read.then_some(answer.records),
                "",
            ),
            Fact::flag("aliases_complete", "Se leyó completa", read && answer.gaps.is_empty()),
            Fact::flag("truncated", "Había más", answer.cut),
            Fact::text("compared", "Cómo se comparó", Some(answer.compared)),
            Fact::text("source_updated_at", "Fecha de la lista", answer.published.as_ref()),
            Fact::text("not_checked", "Qué faltó", Some(gaps.join(" "))),
            Fact::text("errors", "Por qué falló", trouble),
        ])
        .limits([if read {
            "Que no aparezca no es una autorización. Solo dice lo que tenía la lista ese día."
        } else {
            "No se pudo leer. No dice nada sobre la empresa."
        }])
        .sample(answer.sample)
}

fn found(answer: &Answer, hit: &Hit) -> Draft {
    let entry = &hit.entry;
    let record = format!("listing:{}", entry.record);
    let mut draft = Draft::new(Kind::ListRecord, &entry.main_name, {
        let place = locator(answer, &record).content(&digest(entry));
        match &entry.url {
            Some(url) if place.clone().url(url.clone()).source_url.is_some() => {
                place.url(url.clone())
            }
            _ => place,
        }
    })
    .facts([
        Fact::text("matched_name", "Nombre en la lista", Some(&entry.name)),
        Fact::text("method", "En qué coincide", Some(hit.link.as_str())),
        Fact::text("list", "Lista", Some(answer.list.name())),
        Fact::text("programs", "Motivo", entry.reason.as_ref()),
        Fact::text("authority", "Quién lo decidió", entry.authority.as_ref()),
        Fact::text("source_status", "Estado según la fuente", entry.status.as_ref()),
        Fact::text("listed_on", "Desde", entry.since.as_ref()),
        Fact::date("until", "Hasta", entry.until),
        Fact::number("amount", "Valor", entry.amount, "COP"),
        Fact::text("why", "Por qué podría ser", Some(hit.why.join(" "))),
        Fact::text("against", "Por qué podría no ser", Some(hit.against.join(" "))),
    ])
    .limits(["Es una coincidencia. Una persona tiene que revisar si es la misma empresa."])
    .sample(answer.sample);
    draft.event_date = entry.since_date();
    draft.entity = Some(Entity {
        kind: EntityKind::Listed,
        label: entry.main_name.chars().take(500).collect(),
        key: format!("{}:{}", answer.list.id, entry.record).chars().take(300).collect(),
        identifier: Some(entry.record.chars().take(160).collect()),
        identifier_scheme: Some(answer.list.name().chars().take(80).collect()),
    });
    draft
}
