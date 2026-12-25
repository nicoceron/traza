//! Answers about companies in the form that programs have always received.

use std::collections::{BTreeMap, BTreeSet};

use rust_decimal::Decimal;
use serde_json::{Map, Value, json};
use traza_cases::work::{Evidence, EvidenceKind};
use traza_kit::{At, Result, digest};
use traza_net::Via;

use super::{
    directory::{Company, Directory, POOL, Reading},
    procurement::{CONTRACT_ROWS, Link, Linked, Procurement, Signed},
    search::{Answer, Asked, Match, masked},
};
use crate::names::Rank;

/// Days after which a directory reading is called old.
const CURRENT_DAYS: i64 = 7;

/// One company as a search result.
fn candidate(company: &Company, rank: &Rank) -> Value {
    let method = match rank.kind {
        "exact_nit" => "exact_nit",
        "exact_name" => "exact_name",
        "one_edit_suggestion" => "typo_suggestion",
        _ => "token_prefix",
    };
    let mut out = described(company, method);
    out.insert("match_rank".into(), json!(rank.order));
    out.insert(
        "match_details".into(),
        json!({
            "kind": rank.kind,
            "token_edits": i64::from(method == "typo_suggestion"),
            "extra_tokens": rank.order[2],
        }),
    );
    Value::Object(out)
}

fn described(company: &Company, method: &str) -> Map<String, Value> {
    let status = match company.check_digit {
        Some(_) => "source_declared_checksum_valid",
        None => "not_declared_by_source",
    };
    let fields = [
        ("candidate_id", json!(company.candidate_id)),
        ("name", json!(company.name)),
        ("identifier_masked", json!(masked(&company.nit))),
        ("identifier_scheme", json!("NIT_CO_BASE")),
        ("check_digit", json!(company.check_digit.map(|digit| digit.to_string()))),
        ("check_digit_status", json!(status)),
        ("source_ids", json!([company.directory])),
        ("source_years", json!(company.years)),
        ("source_revision_ids", json!([company.revision])),
        ("evidence_page_sha256", json!([company.page_sha256])),
        ("observation_count", json!(company.rows)),
        ("literal_name_conflict", json!(!company.other_names.is_empty())),
        ("match_method", json!(method)),
        ("identity_status", json!("source_observation_not_canonical")),
    ];
    fields.into_iter().map(|(name, value)| (name.to_owned(), value)).collect()
}

/// A company as a case keeps it, with its whole number so that the case is found by it.
pub fn evidence(company: &Company) -> Result<Evidence> {
    let mut payload = described(company, "selected_candidate");
    let profile = &company.profile;
    let facts = [
        ("tax_id", Some(company.nit.clone())),
        ("revision_id", Some(company.revision.clone())),
        ("observed_at", Some(company.observed_at.stamp())),
        ("city", profile.city.clone()),
        ("department", profile.department.clone()),
        ("chamber", profile.chamber.clone()),
        ("activity", profile.activity.clone()),
        ("legal_form", profile.legal_form.clone()),
        ("registration_status", profile.status.clone()),
        ("registered_on", profile.registered_on.map(|day| day.to_string())),
        ("last_renewed_year", profile.renewed.map(|year| year.to_string())),
    ];
    for (name, value) in facts {
        if let Some(value) = value {
            payload.insert(name.into(), json!(value));
        }
    }
    if company.sample {
        payload.insert("sample".into(), json!(true));
    }
    Evidence::new(
        EvidenceKind::Directory,
        &company.candidate_id,
        &company.revision,
        &payload,
        true,
        company.observed_at,
    )
}

/// `organizations.discover`
pub fn discovery(answer: &Answer, limit: usize) -> Value {
    let list = |items: &[Match]| -> Vec<Value> {
        items.iter().take(limit).map(|item| candidate(&item.company, &item.rank)).collect()
    };
    let kind = if matches!(answer.asked, Asked::Nit(_)) { "nit" } else { "name" };
    let read: Vec<&Reading> =
        answer.readings.iter().filter_map(|(_, read)| read.as_ref().ok()).collect();
    let states: Vec<Value> = answer.readings.iter().map(state).collect();
    let partial = states.iter().any(|state| state["status"] == "unavailable");
    let conflict = answer.matches.iter().any(|item| !item.company.other_names.is_empty());
    let searches: Vec<Value> = read
        .iter()
        .map(|read| {
            json!({
                "source_id": read.directory,
                "candidate_pool_per_source": POOL,
                "total_candidates_scanned": read.evidence.rows,
                "pool_truncated": !read.evidence.complete,
            })
        })
        .collect();
    json!({
        "version": "company-discovery/1",
        "query": answer.asked.public(),
        "kind": kind,
        "candidates": list(&answer.matches),
        "suggestions": list(&answer.suggestions),
        "partial": partial,
        "search": {
            "policy": "bounded-company-name/1",
            "candidate_pool_per_source": POOL,
            "total_candidates_scanned": answer.scanned,
            "scanned_count_scope": "candidate_records_including_repeats_not_sqlite_work",
            "pool_truncated": answer.cut,
            "suggestions_complete": false,
            "suggestions_not_proof": true,
            "request_budget_seconds": 10,
            "per_source": searches,
        },
        "truncated": answer.matches.len() > limit || answer.cut,
        "ambiguous": answer.matches.len() > 1 || conflict,
        "coverage": coverage(&read, &states),
        "freshness": freshness(&read),
        "warnings": warnings(partial),
        "auto_merge": false,
    })
}

/// Whether one directory answered, and why not.
fn state((directory, read): &(Directory, Result<Reading>)) -> Value {
    let mut out = json!({"source_id": directory, "scope": directory.scope(), "reasons": []});
    match read {
        Ok(read) => {
            out["status"] = json!("loaded");
            out["source_rows"] = json!(read.evidence.rows);
            out["exclusions"] = json!(read.left_out);
        }
        Err(error) if crate::portal::switched_off(error) => {
            out["status"] = json!("not_loaded");
            out["reasons"] = json!(["no_accepted_generation"]);
        }
        Err(error) => {
            out["status"] = json!("unavailable");
            out["reasons"] = json!([error.code()]);
        }
    }
    out
}

fn coverage(read: &[&Reading], states: &[Value]) -> Value {
    let mut exclusions: BTreeMap<&str, u64> = BTreeMap::new();
    for (reason, count) in read.iter().flat_map(|read| &read.left_out) {
        *exclusions.entry(reason).or_default() += count;
    }
    let rows: usize = read.iter().map(|read| read.evidence.rows).sum();
    let companies: usize = read.iter().map(|read| read.companies.len()).sum();
    let left_out: u64 = exclusions.values().sum();
    json!({
        "source_ids": read.iter().map(|read| read.directory).collect::<Vec<_>>(),
        "scope": "retained_corporate_source_observations",
        "all_companies": false,
        // Counts are of what this search read, because the directories answer in place.
        "counts_scope": "rows_read_for_this_search",
        "source_rows": rows,
        "retained_observations": (rows as u64).saturating_sub(left_out),
        "candidate_count": companies,
        "excluded_rows": left_out,
        "exclusions": exclusions,
        "publication_scan_complete": false,
        "blocked_sources": {"DANE_REE": "export_not_verified"},
        "per_source": states,
    })
}

fn freshness(read: &[&Reading]) -> Value {
    let age = |at: At| (*At::now() - *at).num_seconds().max(0);
    let state = |at: At| if age(at) <= CURRENT_DAYS * 86_400 { "fresh" } else { "stale" };
    let each: Vec<Value> = read
        .iter()
        .map(|read| {
            json!({
                "source_id": read.directory,
                "observed_at": read.evidence.fetched_at,
                "age_seconds": age(read.evidence.fetched_at),
                "status": state(read.evidence.fetched_at),
                "revision_id": read.revision,
            })
        })
        .collect();
    let Some(oldest) = read.iter().min_by_key(|read| read.evidence.fetched_at) else {
        return Value::Null;
    };
    let at = oldest.evidence.fetched_at;
    json!({
        "observed_at": at,
        "age_seconds": age(at),
        "status": state(at),
        "revision_id": oldest.revision,
        "per_source": each,
    })
}

fn warnings(partial: bool) -> Vec<&'static str> {
    let mut out = vec![
        "Before/after revision checks are not a server-side snapshot guarantee.",
        "Brand aliases are not inferred.",
        "No canonical merge or RUT verification.",
        "No result does not establish company nonexistence.",
        "Registration status is a literal source claim, not an active-company approval.",
        "Source registrations remain distinct; no cross-source NIT merge.",
        "Typo suggestions are bounded lexical hints, not identity evidence or exhaustive results.",
    ];
    if partial {
        out.push(
            "Partial search: unavailable sources are not empty; counts cover successful sources only.",
        );
    }
    out
}

/// `organizations.candidate.procurement`
pub fn procurement(company: &Company, found: &Procurement) -> Value {
    let matched = found.counts().get(&Link::Own).copied().unwrap_or(0);
    let shared = found
        .accounts
        .iter()
        .filter(|account| matches!(account.doubt, Some(Link::Shared | Link::Lost)))
        .count();
    let identity = match (&found.signed, found.registry.codes) {
        (_, 0) => "not_observed",
        (None, _) => "unresolved",
        _ if shared == 0 => "exact",
        (_, codes) if shared == codes => "ambiguous",
        _ => "partially_ambiguous",
    };
    let outcome = match (&found.signed, found.registry.codes) {
        (_, 0) => "no_provider_code",
        (None, _) => "provider_code_bound_exceeded",
        _ if identity == "ambiguous" => "ambiguous_identity",
        _ if matched > 0 => "matched_contracts",
        _ => "no_matched_contracts_in_cohort",
    };
    let responses: Vec<Value> = found
        .steps
        .iter()
        .map(|step| {
            json!({
                "role": step.role, "url": step.url, "query_sha256": step.query_sha256,
                "retrieved_at": step.read_at, "body_sha256": step.sha256, "size_bytes": step.size,
            })
        })
        .collect();
    let source = |index: usize| format!("www.datos.gov.co:{}", found.tables[index].dataset);
    let updated = |index: usize| found.tables[index].revision.parse::<u64>().unwrap_or(0);
    let schema = |index: usize| digest(&columns_used(found, index));
    let live = found.evidence.iter().any(|one| one.via == Via::Live);
    json!({
        "version": "company-procurement-join/1",
        "join_id": "secop2-company-provider-bridge/1",
        "checked_at": found.steps.iter().map(|step| step.read_at).max(),
        "cache_status": if live { "fetched" } else { "reused" },
        "retention": "organization_projection_only",
        "auto_merge": false,
        "name_matching_used": false,
        "revenue_inference": false,
        "cohort": {
            "basis": "contract_signature_date",
            "field": "fecha_de_firma",
            "start_inclusive": found.period.from,
            "end_exclusive": found.period.until,
            "temporal_mode": "as_observed_source_snapshot",
        },
        "directory_identity": {
            "binding": "exact_nit_base_of_accepted_directory_candidate",
            "candidate_id": company.candidate_id,
            "directory_observed_at": company.observed_at,
            "directory_revision_id": company.revision,
            "identifier_masked": masked(&company.nit),
            "identifier_scheme": "NIT_CO_BASE",
            "literal_name_conflict": !company.other_names.is_empty(),
            "source_ids": [company.directory],
        },
        "partition": {
            "accepted": true,
            "temporal_mode": "as_observed_source_snapshot",
            "partition_receipt_sha256": digest(&responses),
            "rows_updated_at": {source(0): updated(0), source(1): updated(1)},
            "schema_sha256": {source(0): schema(0), source(1): schema(1)},
        },
        "identity_resolution": identity,
        "outcome": outcome,
        "provider_accounts": accounts(found),
        "cardinality": cardinality(found, shared),
        "counts": found.signed.as_ref().map(|signed| counts(found, signed)),
        "registered_value": value(found, matched),
        "contracts": found.signed.as_ref().map(|signed| contracts(found, signed)).unwrap_or_default(),
        "contracts_truncated": found.signed.as_ref().is_some_and(|signed| signed.cut),
        "responses": responses,
        "limitations": LIMITS,
    })
}

const LIMITS: [&str; 5] = [
    "Unión exacta por el NIT del directorio aceptado, la cuenta de proveedor en SECOP II (qmzu-gj57) y el contrato (jbjy-vk9h). No se usan nombres para unir.",
    "El NIT se busca sin puntos, con puntos y con o sin dígito de verificación. Otra escritura en la fuente no participa.",
    "Valor registrado de contratos en COP nominales según la fuente. No son pagos, facturación, ingresos ni participación de mercado.",
    "Cohorte por fecha de firma. Un contrato registrado no es ejecución ni pago.",
    "Ausencia de contratos en la cohorte no prueba ausencia de relación comercial.",
];

/// The type of the columns that decide the join, so a change in them is noticed.
fn columns_used(found: &Procurement, index: usize) -> BTreeMap<&'static str, String> {
    const USED: [&[&str]; 2] = [
        &["nit", "codigo", "fecha_creacion"],
        &[
            "id_contrato",
            "codigo_proveedor",
            "nit_entidad",
            "nombre_entidad",
            "fecha_de_firma",
            "valor_del_contrato",
            "estado_contrato",
        ],
    ];
    let columns = &found.tables[index].columns;
    let kind = |name: &&'static str| (*name, columns.get(*name).cloned().unwrap_or_default());
    USED[index].iter().map(kind).collect()
}

fn ordinal(found: &Procurement, code: &str) -> usize {
    found.accounts.iter().position(|account| account.code == code).unwrap_or_default() + 1
}

fn records(signed: &Signed, code: &str) -> u64 {
    signed.groups.iter().filter(|group| group.code == code).map(|group| group.records).sum()
}

fn accounts(found: &Procurement) -> Vec<Value> {
    let Some(signed) = &found.signed else { return Vec::new() };
    let one = |account: &super::procurement::Account| {
        json!({
            "account": ordinal(found, &account.code),
            "resolution": account.doubt.map_or("exact", Link::as_str),
            "registered_on": account.since,
            "records_in_cohort": records(signed, &account.code),
            "undated_records": signed.undated.get(&account.code).copied().unwrap_or(0),
        })
    };
    found.accounts.iter().map(one).collect()
}

fn cardinality(found: &Procurement, shared: usize) -> Value {
    let signed = found.signed.as_ref();
    let each: Option<Vec<u64>> = signed.map(|signed| {
        found.accounts.iter().map(|account| records(signed, &account.code)).collect()
    });
    let own = |signed: &Signed| -> usize {
        let own = signed.rows.iter().filter(|item| item.link == Link::Own);
        own.filter_map(|item| item.row.text("nit_entidad")).collect::<BTreeSet<_>>().len()
    };
    json!({
        "provider_registry_rows": found.registry.rows,
        "provider_rows_without_code": found.registry.without_code,
        "provider_rows_unsupported_code": found.registry.unsupported_code,
        "provider_codes": found.registry.codes,
        "provider_codes_shared": signed.map(|_| shared),
        "provider_codes_without_contracts_in_cohort":
            each.as_ref().map(|each| each.iter().filter(|count| **count == 0).count()),
        "contract_records_in_cohort": each.as_ref().map(|each| each.iter().sum::<u64>()),
        "contract_rows_returned": signed.map(|signed| signed.rows.len()),
        "max_records_per_provider_code":
            each.as_ref().map(|each| each.iter().copied().max().unwrap_or(0)),
        "matched_buyers": signed.filter(|signed| signed.complete).map(own),
        "rows_complete": signed.map(|signed| signed.complete),
    })
}

fn counts(found: &Procurement, signed: &Signed) -> Value {
    let counts = found.counts();
    let of = |link: Link| counts.get(&link).copied().unwrap_or(0);
    let reasons = [Link::Lost, Link::Shared, Link::Undated, Link::Unsplit];
    let unresolved: BTreeMap<&str, u64> =
        reasons.into_iter().map(|link| (link.as_str(), of(link))).collect();
    json!({
        "matched_records": of(Link::Own),
        "unmatched": {
            "contract_signature_date_missing": signed.undated.values().sum::<u64>(),
            Link::Early.as_str(): of(Link::Early),
        },
        "unresolved": unresolved,
    })
}

/// The registered value of a row: the amount, that there is none, or that it is not an amount.
fn registered(row: &traza_net::Rec) -> (Option<Decimal>, &'static str) {
    match row.decimal("valor_del_contrato").filter(|value| !value.is_sign_negative()) {
        Some(value) => (Some(value), "present"),
        None if row.text("valor_del_contrato").is_none() => (None, "missing"),
        None => (None, "invalid"),
    }
}

/// The sum of the attributed contracts, only when rows and the source's own sums agree.
fn value(found: &Procurement, matched: u64) -> Value {
    let answer = |status: &str, amount: Option<Decimal>, contracts: Option<u64>, reasons| {
        json!({
            "status": status,
            "amount": amount.map(|amount| amount.normalize().to_string()),
            "contracts": contracts,
            "currency": "COP",
            "withheld_reasons": reasons,
        })
    };
    let Some(signed) = &found.signed else {
        return answer("not_applicable", None, None, BTreeSet::<&str>::new());
    };
    if matched == 0 {
        return answer("no_matched_contracts", None, Some(0), BTreeSet::new());
    }
    let own: Vec<&Linked> = signed.rows.iter().filter(|item| item.link == Link::Own).collect();
    let mut reasons = BTreeSet::new();
    if !signed.complete {
        reasons.insert(if signed.cut {
            "PARTITION_EXCEEDS_VERIFIABLE_ROWS"
        } else {
            "AGGREGATE_ROW_COUNT_MISMATCH"
        });
    } else {
        let ids: Vec<Option<&str>> = own.iter().map(|item| item.row.known("id_contrato")).collect();
        if ids.contains(&None) {
            reasons.insert("MISSING_CONTRACT_ID");
        } else if ids.iter().collect::<BTreeSet<_>>().len() != ids.len() {
            reasons.insert("DUPLICATE_CONTRACT_ID");
        }
        if own.iter().any(|item| registered(&item.row).1 != "present") {
            reasons.insert("INCOMPLETE_REGISTERED_VALUE");
        }
        if !sums_agree(signed) {
            reasons.insert("AGGREGATE_ROW_VALUE_MISMATCH");
        }
    }
    if reasons.is_empty() {
        let total = own.iter().filter_map(|item| registered(&item.row).0).sum();
        return answer("computed", Some(total), Some(own.len() as u64), reasons);
    }
    answer("withheld", None, Some(matched), reasons)
}

/// Whether the rows add up to what the source counted and added by itself.
fn sums_agree(signed: &Signed) -> bool {
    let rows = signed.rows.iter();
    let (mut priced, mut ids, mut value) = (0, 0, Decimal::ZERO);
    for item in rows {
        ids += u64::from(item.row.known("id_contrato").is_some());
        if let (Some(amount), _) = registered(&item.row) {
            priced += 1;
            value += amount;
        }
    }
    let total =
        |of: fn(&super::procurement::Group) -> u64| signed.groups.iter().map(of).sum::<u64>();
    priced == total(|group| group.priced)
        && ids == total(|group| group.ids)
        && value == signed.groups.iter().map(|group| group.value).sum::<Decimal>()
}

fn contracts(found: &Procurement, signed: &Signed) -> Vec<Value> {
    let digits = |text: &str| text.bytes().all(|b| b.is_ascii_digit()) && text.len() <= 20;
    let one = |item: &Linked| {
        let (amount, status) = registered(&item.row);
        json!({
            "source_row_id": item.row.text(":id").unwrap_or("0"),
            "contract_id": item.row.known("id_contrato"),
            "provider_account": ordinal(found, &item.code),
            "classification": item.link,
            "signature_date": item.signed,
            "buyer_identifier": item.row.known("nit_entidad").filter(|text| digits(text)),
            "buyer_name": item.row.known("nombre_entidad"),
            "registered_value": amount.map(|amount| amount.normalize().to_string()),
            "value_status": status,
            "source_status": item.row.known("estado_contrato"),
        })
    };
    // Programs have always received the oldest first.
    signed.rows.iter().rev().take(CONTRACT_ROWS).map(one).collect()
}
