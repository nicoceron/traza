"""Deterministic ANDA discovery metadata; never a survey estimation/approval engine.

Offline build is the default. --capture-current performs a bounded P07 catalog
reconciliation and captures only the additive study 914 metadata projection.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import re
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from releases.native_stack_r1.source_foundation_supplemental import (
    ANDA_SUPPLEMENT_NAME,
    _anda_title_claims,
    _safe_text,
)

VERSION = "survey-discovery/1"
BASE = "https://microdatos.dane.gov.co/index.php"
DEFAULT_OUTPUT = Path(__file__).parent / "data" / "survey-discovery"
DEFAULT_HISTORY = (
    Path(__file__).resolve().parents[3] / "col-data-engine" / "dane-anda-studies-final.jsonl.gz"
)
MAX_LINE = 32 * 1024 * 1024
INSTITUTION = re.compile(
    r"^(?:Departamento|Direcci[oó]n|Instituto|Ministerio|Superintendencia|C[aá]mara|"
    r"Banco|Unidad|Agencia|Oficina|DANE\b|Fuerza|ARMADA)",
    re.IGNORECASE,
)
GAPS = [
    "discovery_only_not_semantically_approved",
    "current_microdata_access_and_revision_not_verified",
    "module_observation_unit_and_join_keys_unreviewed",
    "question_units_recall_periods_categories_and_skip_logic_unreviewed",
    "survey_design_weights_estimation_domains_and_disclosure_controls_unreviewed",
]


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_hash(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def text(value: Any, limit: int = 16384) -> str | None:
    """Allowlisted metadata only; reject contact-like numbers, emails, secrets."""
    clean = _safe_text(value, limit=limit)
    if clean and (re.search(r"\d{7,}", clean) or re.search(r"\+\d[\d ()-]{9,}", clean)):
        return None
    return clean


def obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def sequence(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def official_url(value: Any) -> str | None:
    clean = text(value, 4096)
    if not clean:
        return None
    try:
        parsed = urlsplit(clean)
        port = parsed.port
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname != "microdatos.dane.gov.co"
        or parsed.username
        or parsed.password
        or port not in (None, 443)
        or parsed.query
        or parsed.fragment
    ):
        return None
    return clean


class ListingTitles(HTMLParser):
    """Only retain text inside numeric-study links; never author/contact text."""

    def __init__(self) -> None:
        super().__init__()
        self.current: int | None = None
        self.parts: list[str] = []
        self.titles: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href", "")
            match = re.fullmatch(re.escape(BASE) + r"/catalog/(\d+)/?", href)
            self.current = int(match[1]) if match else None
            self.parts = []

    def handle_data(self, data):
        if self.current is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current is not None:
            title = text(" ".join(self.parts), 4096)
            if title:
                self.titles[str(self.current)] = title
            self.current = None


def records(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    with gzip.open(path, "rb") as stream:
        ordinal = 0
        while line := stream.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                raise ValueError("SURVEY_INPUT_LINE_LIMIT")
            ordinal += 1
            value = json.loads(line)
            if not isinstance(value, dict) or type(value.get("study_id")) is not int:
                raise ValueError("SURVEY_STUDY_ID_REQUIRED")
            yield ordinal, value


def write_json(path: Path, value: Any) -> None:
    path.write_text(canonical(value) + "\n", encoding="utf-8")


def write_rows(path: Path, rows: list[dict[str, Any]]) -> dict[str, Any]:
    with path.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as out:
        for row in rows:
            out.write((canonical(row) + "\n").encode())
    return {"records": len(rows), "sha256": file_hash(path), "bytes": path.stat().st_size}


def metadata_projection(record: dict[str, Any]) -> dict[str, Any]:
    """No doc authors, contacts, sample bodies, value labels, or arbitrary recursion."""
    study = obj(obj(record.get("metadata")).get("study_desc"))
    statement = obj(study.get("title_statement"))
    info = obj(study.get("study_info"))
    clean_info: dict[str, Any] = {}
    for key in ("analysis_unit", "universe", "geog_coverage", "geog_unit", "data_kind"):
        clean_info[key] = text(info.get(key))
    for key in ("coll_dates", "time_periods"):
        clean_info[key] = [
            {field: text(item.get(field), 2048) for field in ("start", "end", "cycle")}
            for item in sequence(info.get(key))
            if isinstance(item, dict)
        ]
    institutions = []
    omitted = 0
    for entity in sequence(study.get("authoring_entity")):
        entity = obj(entity)
        name, affiliation = text(entity.get("name")), text(entity.get("affiliation"))
        if name and INSTITUTION.match(name):
            institutions.append(
                {
                    "name": name,
                    "affiliation": affiliation
                    if affiliation
                    and (
                        INSTITUTION.match(affiliation) or affiliation.lower().startswith("gobierno")
                    )
                    else None,
                }
            )
        else:
            omitted += 1
    return {
        "study_desc": {
            "title_statement": {
                k: text(statement.get(k), 4096)
                for k in ("title", "idno", "alt_title", "translated_title")
            },
            "study_info": clean_info,
            "authoring_entity": institutions,
        },
        "producer_entries_omitted": omitted,
    }


def walk_members(files: list[Any]) -> Iterator[tuple[dict[str, Any], dict[str, Any], str]]:
    def children(items: list[Any], pointer: str, depth: int):
        if depth > 8:
            raise ValueError("SURVEY_ARCHIVE_DEPTH_LIMIT")
        for index, value in enumerate(items):
            if not isinstance(value, dict):
                raise ValueError("SURVEY_MEMBER_SHAPE")
            path = f"{pointer}/{index}"
            yield value, path
            yield from children(sequence(value.get("members")), path + "/members", depth + 1)

    for index, file in enumerate(files):
        if not isinstance(file, dict):
            raise ValueError("SURVEY_FILE_SHAPE")
        for member, pointer in children(
            sequence(file.get("members")), f"/data_files/{index}/members", 0
        ):
            yield file, member, pointer


def module_schema(member: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    headers = sequence(member.get("headers"))
    labels = obj(member.get("column_labels"))
    origin = "headers"
    if not headers:
        # Read dictionary keys only, never sample values or sample value hashes.
        headers = sorted(
            {k for row in sequence(member.get("rows")) if isinstance(row, dict) for k in row}
        )
        origin = "sample_keys" if headers else "unavailable"
    fields, definitions = [], []
    for position, header in enumerate(headers):
        key = text(header, 512)
        label = text(labels.get(header), 4096) if isinstance(header, str) else None
        definition = {
            "source_field_key": key,
            "question_label_untrusted": label,
            "label_kind": "source_column_label" if label else "unavailable",
            "meaning_status": "unreviewed_source_label"
            if label and label.casefold() != str(key).casefold()
            else "code_only_meaning_unknown",
            "unit": None,
            "unit_status": "unresolved",
            "semantic_approved": False,
        }
        definition_id = digest(definition)
        definitions.append({"definition_id": definition_id, **definition})
        fields.append(
            {
                "position": position,
                "definition_id": definition_id,
                "header_origin": origin,
                "key_withheld_or_anonymous": key is None,
            }
        )
    # Preserve dictionary entries absent from the observed schema, without
    # inventing column positions or joining similarly spelled field codes.
    for key in sorted(set(labels) - {h for h in headers if isinstance(h, str)}):
        safe_key, label = text(key, 512), text(labels[key], 4096)
        definition = {
            "source_field_key": safe_key,
            "question_label_untrusted": label,
            "label_kind": "source_column_label" if label else "unavailable",
            "meaning_status": "orphan_label_no_header_binding",
            "unit": None,
            "unit_status": "unresolved",
            "semantic_approved": False,
        }
        definition_id = digest(definition)
        definitions.append({"definition_id": definition_id, **definition})
        fields.append(
            {
                "position": None,
                "definition_id": definition_id,
                "header_origin": "orphan_column_label",
                "key_withheld_or_anonymous": safe_key is None,
            }
        )
    return fields, definitions


def build(history: Path, output: Path) -> dict[str, Any]:
    """Build an offline, self-contained metadata index from pinned real inputs."""
    history, output = history.resolve(), output.resolve()
    supplement = output / ANDA_SUPPLEMENT_NAME
    reconciliation_path = output / "catalog-reconciliation.json"
    reconciliation = json.loads(reconciliation_path.read_text())
    if reconciliation["historical_sha256"] != file_hash(history):
        raise ValueError("SURVEY_HISTORICAL_PIN_MISMATCH")
    if reconciliation["supplement_sha256"] != file_hash(supplement):
        raise ValueError("SURVEY_SUPPLEMENT_PIN_MISMATCH")
    current_ids = reconciliation["current_ids"]
    if len(current_ids) != len(set(current_ids)) or any(type(i) is not int for i in current_ids):
        raise ValueError("SURVEY_CURRENT_IDS_INVALID")
    studies, modules, distributions = [], [], []
    schemas: dict[str, dict[str, Any]] = {}
    definitions: dict[str, dict[str, Any]] = {}
    seen: set[int] = set()
    family_counts: Counter[str] = Counter()
    counters: Counter[str] = Counter()
    for input_path, input_role in ((history, "historical"), (supplement, "append_only_supplement")):
        input_sha = file_hash(input_path)
        for ordinal, record in records(input_path):
            study_id = record["study_id"]
            if study_id <= 0 or study_id in seen:
                raise ValueError("SURVEY_DUPLICATE_OR_INVALID_STUDY_ID")
            seen.add(study_id)
            metadata = metadata_projection(record)
            study = metadata["study_desc"]
            statement, info = study["title_statement"], study["study_info"]
            files = sequence(record.get("data_files"))
            provenance = {
                "input": input_path.name,
                "input_sha256": input_sha,
                "record_ordinal": ordinal,
                "input_role": input_role,
            }
            family = statement.get("alt_title")
            listing_title = text(obj(reconciliation.get("listing_titles")).get(str(study_id)), 4096)
            family_counts[family or "unresolved"] += 1
            studies.append(
                {
                    "study_id": study_id,
                    "source_identity": f"dane-anda:study:{study_id}",
                    "title_untrusted": statement.get("title") or listing_title,
                    "current_listing_title_claim": listing_title,
                    "title_basis": "historical_title_statement"
                    if statement.get("title")
                    else "current_listing_or_unresolved",
                    "idno_untrusted": statement.get("idno"),
                    "title_claims": _anda_title_claims({"metadata": metadata}),
                    "family_claim": family,
                    "family_basis": "title_statement.alt_title; not canonical classification",
                    "wave_claims": {
                        "idno": statement.get("idno"),
                        "title": statement.get("title"),
                        "collection_dates": info["coll_dates"],
                        "reference_periods": info["time_periods"],
                    },
                    "observation_unit_claim": info["analysis_unit"],
                    "universe_claim": info["universe"],
                    "geography_claim": {k: info[k] for k in ("geog_coverage", "geog_unit")},
                    "catalog_host": "microdatos.dane.gov.co",
                    "producer_claims": study["authoring_entity"],
                    "producer_entries_omitted": metadata["producer_entries_omitted"],
                    "producer_semantics": "host_is_not_producer; institution claims only; "
                    "personal author names omitted",
                    "study_url": f"{BASE}/catalog/{study_id}",
                    "metadata_url": f"{BASE}/metadata/export/{study_id}/json",
                    "historical_study_ok": record.get("ok")
                    if type(record.get("ok")) is bool
                    else None,
                    "file_records": len(files),
                    "files_with_errors": sum(bool(f.get("error")) for f in files),
                    "access_status": "historical_evidence_only"
                    if files
                    else "metadata_only_no_file_receipt",
                    "source_observed_at": text(record.get("retrieved_at"), 128),
                    "current_listing_present": study_id in current_ids,
                    "semantic_approved": False,
                    "unresolved": GAPS,
                    "provenance": provenance,
                }
            )
            for index, file in enumerate(files):
                pointer = f"/data_files/{index}"
                distributions.append(
                    {
                        "distribution_id": digest([study_id, pointer]),
                        "study_id": study_id,
                        "file_id": text(str(file.get("file_id")), 512)
                        if file.get("file_id") is not None
                        else None,
                        "name_untrusted": text(file.get("name"), 1024),
                        "official_download_url": official_url(file.get("download_url")),
                        "historical_downloaded_bytes": file.get("downloaded_bytes")
                        if type(file.get("downloaded_bytes")) is int
                        else None,
                        "historical_ok": file.get("ok") if type(file.get("ok")) is bool else None,
                        "historical_error_present": bool(file.get("error")),
                        "current_access_verified": False,
                        "raw_archive_retained_by_registry": False,
                        "semantic_approved": False,
                        "provenance": {**provenance, "pointer": pointer},
                    }
                )
            for file, member, pointer in walk_members(files):
                fields, variable_definitions = module_schema(member)
                schema_id = digest(fields)
                schemas[schema_id] = {
                    "schema_id": schema_id,
                    "fields": fields,
                    "sharing_means": "identical_metadata_only_not_join_or_semantic_equivalence",
                }
                for definition in variable_definitions:
                    definitions[definition["definition_id"]] = definition
                label_count = sum(
                    d["question_label_untrusted"] is not None for d in variable_definitions
                )
                sample_count = len(sequence(member.get("rows")))
                counters.update(
                    member_occurrences=1,
                    field_occurrences=len(fields),
                    labelled_field_occurrences=label_count,
                    sample_row_occurrences=sample_count,
                )
                modules.append(
                    {
                        "module_id": digest([study_id, pointer]),
                        "study_id": study_id,
                        "name_untrusted": text(member.get("name"), 1024),
                        "format": text(member.get("format"), 64),
                        "schema_id": schema_id,
                        "field_count": len(fields),
                        "labelled_field_count": label_count,
                        "historical_sample_row_occurrences": sample_count,
                        "historical_error_present": bool(file.get("error") or member.get("error")),
                        "archive_container": bool(member.get("members")),
                        "distribution_id": digest([study_id, pointer.split("/members/", 1)[0]]),
                        "observation_unit": None,
                        "observation_unit_status": "unresolved; study claim is not module approval",
                        "current_access_verified": False,
                        "semantic_approved": False,
                        "provenance": {**provenance, "pointer": pointer},
                    }
                )
    if seen != set(current_ids):
        raise ValueError("SURVEY_CURRENT_ID_RECONCILIATION_MISMATCH")
    studies.sort(key=lambda row: row["study_id"])
    modules.sort(key=lambda row: row["module_id"])
    distributions.sort(key=lambda row: row["distribution_id"])
    variable_rows = [definitions[k] for k in sorted(definitions)]
    schema_rows = [schemas[k] for k in sorted(schemas)]
    artifacts = {}
    for name, rows in (
        ("studies", studies),
        ("distributions", distributions),
        ("modules", modules),
        ("schemas", schema_rows),
        ("variables", variable_rows),
    ):
        artifacts[name + ".jsonl.gz"] = write_rows(output / (name + ".jsonl.gz"), rows)
    index_path = output / "search.sqlite3"
    build_index(index_path, studies, modules, schema_rows, variable_rows)
    artifacts[index_path.name] = {
        "sha256": file_hash(index_path),
        "bytes": index_path.stat().st_size,
    }
    manifest = {
        "schema_version": VERSION,
        "historical_sha256": file_hash(history),
        "supplement_sha256": file_hash(supplement),
        "catalog_reconciliation_sha256": file_hash(reconciliation_path),
        "builder_sha256": file_hash(Path(__file__)),
        "artifacts": artifacts,
        "counts": {
            "studies": len(studies),
            "distributions": len(distributions),
            "modules": len(modules),
            "schemas": len(schemas),
            "variable_definitions": len(definitions),
            **counters,
        },
        "family_claim_counts": dict(sorted(family_counts.items())),
        "coverage_scope": "all IDs in pinned catalog listing; "
        "not all DANE products or full microdata",
        "raw_sample_values_retained": False,
        "raw_microdata_retained": False,
        "semantic_approved": False,
        "unresolved": GAPS,
        "query_interface": "search(output, query, study_id=None, limit=20); CLI --query",
    }
    write_json(output / "manifest.json", manifest)
    return manifest


def build_index(
    path: Path, studies: list[dict], modules: list[dict], schemas: list[dict], variables: list[dict]
) -> None:
    # Replace only this builder's named derived index. No central database is used.
    if path.exists():
        path.unlink()
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE studies (study_id INTEGER PRIMARY KEY, title TEXT, family TEXT);
            CREATE TABLE modules (
                module_id TEXT PRIMARY KEY, study_id INTEGER, name TEXT, schema_id TEXT);
            CREATE TABLE fields (schema_id TEXT, definition_id TEXT, position INTEGER);
            CREATE TABLE variables (definition_id TEXT PRIMARY KEY, code TEXT, label TEXT);
            CREATE VIRTUAL TABLE study_search USING fts5(
                title, family, tokenize='unicode61 remove_diacritics 2');
            CREATE VIRTUAL TABLE variable_search USING fts5(
                code, label, tokenize='unicode61 remove_diacritics 2');
        """)
        db.executemany(
            "INSERT INTO studies VALUES (?,?,?)",
            [(s["study_id"], s["title_untrusted"], s["family_claim"]) for s in studies],
        )
        db.executemany(
            "INSERT INTO study_search(rowid,title,family) VALUES (?,?,?)",
            [(s["study_id"], s["title_untrusted"], s["family_claim"]) for s in studies],
        )
        db.executemany(
            "INSERT INTO modules VALUES (?,?,?,?)",
            [(m["module_id"], m["study_id"], m["name_untrusted"], m["schema_id"]) for m in modules],
        )
        db.executemany(
            "INSERT INTO fields VALUES (?,?,?)",
            [
                (s["schema_id"], f["definition_id"], f["position"])
                for s in schemas
                for f in s["fields"]
            ],
        )
        db.executemany(
            "INSERT INTO variables VALUES (?,?,?)",
            [
                (v["definition_id"], v["source_field_key"], v["question_label_untrusted"])
                for v in variables
            ],
        )
        db.execute(
            "INSERT INTO variable_search(rowid,code,label) SELECT rowid,code,label FROM variables"
        )
        db.executescript("""
            CREATE INDEX fields_definition ON fields(definition_id);
            CREATE INDEX fields_schema ON fields(schema_id);
            CREATE INDEX modules_schema ON modules(schema_id,study_id);
            CREATE INDEX modules_study ON modules(study_id);
        """)


def search(
    output: Path,
    query: str,
    *,
    study_id: int | None = None,
    family: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict[str, Any]:
    if not 1 <= limit <= 100 or not 0 <= offset <= 10000 or not text(query, 256):
        raise ValueError("SURVEY_QUERY_BOUND")
    tokens = re.findall(r"\w+", query, re.UNICODE)
    if not tokens or len(tokens) > 16:
        raise ValueError("SURVEY_QUERY_TOKENS")
    match = " AND ".join('"' + token + '"*' for token in tokens)
    with sqlite3.connect(
        (output / "search.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        db.row_factory = sqlite3.Row
        study_rows = db.execute(
            "SELECT s.* FROM study_search f JOIN studies s ON s.study_id=f.rowid "
            "WHERE study_search MATCH ? AND (? IS NULL OR s.study_id=?) "
            "AND (? IS NULL OR s.family=?) ORDER BY s.study_id LIMIT ? OFFSET ?",
            (match, study_id, study_id, family, family, limit, offset),
        ).fetchall()
        variable_rows = db.execute(
            "SELECT DISTINCT s.study_id,s.title,m.module_id,m.name AS module,"
            "v.definition_id,v.code,v.label "
            "FROM variable_search f JOIN variables v ON v.rowid=f.rowid "
            "JOIN fields b ON b.definition_id=v.definition_id "
            "JOIN modules m ON m.schema_id=b.schema_id "
            "JOIN studies s ON s.study_id=m.study_id WHERE variable_search MATCH ? "
            "AND (? IS NULL OR s.study_id=?) AND (? IS NULL OR s.family=?) "
            "ORDER BY s.study_id,m.module_id,v.definition_id LIMIT ? OFFSET ?",
            (match, study_id, study_id, family, family, limit, offset),
        ).fetchall()
    return {
        "schema_version": VERSION,
        "studies": [dict(r) for r in study_rows],
        "variables": [dict(r) for r in variable_rows],
        "semantic_approved": False,
        "scope": "bounded metadata matches; labels are source claims, not approved meanings",
    }


async def capture_current(history: Path, output: Path) -> None:
    """At most seven 1-MB catalog pages and one 1-MB metadata request, P07 only."""
    from cpdi_contracts import FetchRequest, HostPolicy, RunContext
    from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient

    target = output / "catalog-reconciliation.json"
    supplement = output / ANDA_SUPPLEMENT_NAME
    if target.exists() or supplement.exists():
        raise ValueError("SURVEY_CAPTURE_APPEND_ONLY_INPUT_EXISTS")
    historical_ids = {r["study_id"] for _, r in records(history)}
    policy = HostPolicy(
        host_policy_id="survey-discovery-metadata",
        allowed_schemes={"https"},
        allowed_hosts={"microdatos.dane.gov.co"},
        allowed_redirect_hosts={"microdatos.dane.gov.co"},
        allowed_methods={"GET"},
        retryable_methods={"GET"},
        retryable_status_codes={429, 500, 502, 503, 504},
        max_concurrency=1,
        requests_per_second=1,
        burst=1,
        connect_timeout_seconds=10,
        read_timeout_seconds=20,
        max_response_bytes=1_000_000,
        max_attempts=1,
        user_agent="CPDI-survey-discovery-metadata/1",
    )

    class Clock:
        def now_utc(self):
            return datetime.now(UTC)

    receipts, pages, current_ids, listing_titles = [], {}, set(), {}
    with tempfile.TemporaryDirectory(prefix="survey-discovery-metadata-") as scratch:
        client = ManagedHttpClient(HostPolicyRegistry([policy]), Path(scratch), clock=Clock())
        try:

            async def fetch(url: str, key: str) -> tuple[str, dict[str, Any]]:
                response = await client.fetch(
                    FetchRequest(
                        source_system_id="dane-anda",
                        asset_id=key,
                        url=url,
                        host_policy_id=policy.host_policy_id,
                        expected_content_types=["text/html", "application/json", "text/plain"],
                        idempotency_key=key,
                    ),
                    RunContext(
                        trace_id="survey-discovery",
                        pipeline_run_id="survey-discovery",
                        package_id="P07",
                        idempotency_key=key,
                        requested_by="survey-discovery",
                    ),
                )
                body = response.local_spool_path.read_text()
                response.local_spool_path.unlink()
                receipt = {
                    "url": url,
                    "body_sha256": response.sha256.hex_digest,
                    "bytes": response.size_bytes,
                    "observed_at": datetime.now(UTC).isoformat(),
                    "status_code": response.observation.status_code,
                }
                receipts.append(receipt)
                return body, receipt

            for attempt, page in enumerate([1, 2, 3, 4, 5, 6, 1]):
                body, receipt = await fetch(
                    f"{BASE}/catalog/?page={page}&ps=100", f"listing-{attempt}"
                )
                ids = set(map(int, re.findall(r'index\.php/catalog/(\d+)(?:["/?#])', body)))
                if len(ids) != (71 if page == 6 else 100):
                    raise ValueError("SURVEY_CATALOG_PAGE_COUNT_DRIFT")
                ranges = re.findall(
                    r"Mostrando\s+(\d+)\s*-\s*(\d+)\s+de\s+(\d+)", re.sub("<[^>]+>", " ", body)
                )
                if not ranges or ranges[0] != (
                    str((page - 1) * 100 + 1),
                    str(min(page * 100, 571)),
                    "571",
                ):
                    raise ValueError("SURVEY_CATALOG_RANGE_DRIFT")
                receipt["study_ids"] = sorted(ids)
                parser = ListingTitles()
                parser.feed(body)
                if set(map(int, parser.titles)) != ids:
                    raise ValueError("SURVEY_LISTING_TITLE_COVERAGE")
                if attempt == 6:
                    if ids != pages[1]:
                        raise ValueError("SURVEY_CATALOG_CHANGED_DURING_SCAN")
                else:
                    if current_ids & ids:
                        raise ValueError("SURVEY_CATALOG_PAGINATION_OVERLAP")
                    pages[page] = ids
                    current_ids.update(ids)
                    listing_titles.update(parser.titles)
            if current_ids - historical_ids != {914} or historical_ids - current_ids:
                raise ValueError("SURVEY_UNEXPECTED_CATALOG_CHURN_REVIEW_REQUIRED")
            body, receipt = await fetch(f"{BASE}/metadata/export/914/json", "study-914-metadata")
            metadata = metadata_projection({"metadata": json.loads(body)})
            if metadata["study_desc"]["title_statement"]["idno"] != "DANE-DIMPE-EMICRON-2025":
                raise ValueError("SURVEY_STUDY_914_IDENTITY_MISMATCH")
            addition = {
                "study_id": 914,
                "study_url": f"{BASE}/catalog/914",
                "metadata_url": f"{BASE}/metadata/export/914/json",
                "metadata": metadata,
                "retrieved_at": receipt["observed_at"],
                "data_files": [],
                "access_status": "metadata_only_no_microdata_requested",
                "source_receipt": receipt,
            }
        finally:
            await client.close()
    output.mkdir(parents=True, exist_ok=True)
    write_rows(supplement, [addition])
    write_json(
        target,
        {
            "schema_version": VERSION,
            "historical_sha256": file_hash(history),
            "supplement_sha256": file_hash(supplement),
            "current_ids": sorted(current_ids),
            "added_ids": [914],
            "missing_ids": [],
            "receipts": receipts,
            "listing_titles": listing_titles,
            "listing_scope": "six pages plus first-page recheck, not an atomic server snapshot",
            "raw_metadata_bodies_retained": False,
            "microdata_requested": False,
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=DEFAULT_HISTORY)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--capture-current", action="store_true")
    parser.add_argument("--query")
    parser.add_argument("--study-id", type=int)
    parser.add_argument("--family")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args()
    if args.query:
        print(
            canonical(
                search(
                    args.output,
                    args.query,
                    study_id=args.study_id,
                    family=args.family,
                    limit=args.limit,
                    offset=args.offset,
                )
            )
        )
        return
    if args.capture_current:
        asyncio.run(capture_current(args.history, args.output))
    manifest = build(args.history, args.output)
    print(canonical({"manifest": str(args.output / "manifest.json"), "counts": manifest["counts"]}))


if __name__ == "__main__":
    main()
