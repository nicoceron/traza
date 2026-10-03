"""Read-only, bounded survey discovery and source-pinned published estimates.

No microdata is loaded by a request. The metadata SQLite index is immutable;
published aggregate releases are verified once and reused across callers.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import re
import sqlite3
import unicodedata
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cpdi_contracts import ContractViolation, NotFound

MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ARTIFACT_BYTES = 256 * 1024 * 1024
MAX_RELEASE_BYTES = 512 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_ROWS = 100000
MAX_FILES = 32
REQUIRED = {
    "survey-discovery": {"studies.jsonl.gz", "search.sqlite3"},
    "survey-indicators": {
        "indicators.jsonl.gz",
        "evidence.json.gz",
        "acquisition.json",
        "study-bindings.json",
    },
    "household-indicators": {
        "indicators.jsonl.gz",
        "cell-evidence.json",
        "acquisition.json",
        "verification.json",
        "study-bindings.json",
        "publications.json",
    },
}
BOUND_STUDIES = {
    "household-indicators": {"566", "743", "864", "905", "909", "914"},
    "survey-indicators": {"550", "691", "910"},
}


@dataclass
class _Budget:
    decoded: int = 0
    rows: int = 0
    disk: int = 0
    files: int = 0


def _require(condition: bool, code: str = "SURVEY_RELEASE_INVALID") -> None:
    if not condition:
        raise ContractViolation("Survey release validation failed.", code=code)


def _manifest(root: Path, budget: _Budget | None = None) -> tuple[dict, str]:
    with (root / "manifest.json").open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    _require(len(raw) <= MAX_MANIFEST_BYTES, "SURVEY_MANIFEST_LIMIT")
    value = json.loads(raw)
    declarations = value.get("artifacts", value.get("files", {}))
    _require(isinstance(declarations, dict) and bool(declarations))
    _require(REQUIRED[root.name] <= declarations.keys(), "SURVEY_REQUIRED_ARTIFACT_MISSING")
    _require(len(declarations) <= MAX_FILES, "SURVEY_FILE_LIMIT")
    for name, declaration in declarations.items():
        _require(isinstance(name, str) and Path(name).name == name)
        path = root / name
        _require(path.resolve().is_relative_to(root.resolve()))
        size = path.stat().st_size
        _require(size <= MAX_ARTIFACT_BYTES, "SURVEY_ARTIFACT_LIMIT")
        if budget is not None:
            budget.disk += size
            budget.files += 1
            _require(budget.disk <= MAX_RELEASE_BYTES, "SURVEY_RELEASE_LIMIT")
            _require(budget.files <= MAX_FILES, "SURVEY_FILE_LIMIT")
        with path.open("rb") as stream:
            _require(hashlib.file_digest(stream, "sha256").hexdigest() == declaration["sha256"])
    return value, hashlib.sha256(raw).hexdigest()


def _lines(path: Path, budget: _Budget):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        while line := stream.readline(MAX_LINE_BYTES + 1):
            _require(len(line) <= MAX_LINE_BYTES, "SURVEY_LINE_LIMIT")
            budget.decoded += len(line)
            _require(budget.decoded <= MAX_DECOMPRESSED_BYTES, "SURVEY_DECOMPRESSED_LIMIT")
            yield line


def _rows(path: Path, budget: _Budget):
    for line in _lines(path, budget):
        budget.rows += 1
        _require(budget.rows <= MAX_ROWS, "SURVEY_ROW_LIMIT")
        row = json.loads(line)
        _require(isinstance(row, dict))
        yield row


def _json(path: Path, budget: _Budget):
    return json.loads(b"".join(_lines(path, budget)))


def _official_url(value: str) -> bool:
    if not isinstance(value, str):
        return False
    url = urlsplit(value)
    return (
        url.scheme == "https"
        and url.netloc == "www.dane.gov.co"
        and not url.query
        and not url.fragment
    )


def _match(query: str) -> str | None:
    _require(isinstance(query, str) and len(query) <= 120, "SURVEY_QUERY_INVALID")
    if not query.strip():
        return None
    tokens = re.findall(r"\w+", query, re.UNICODE)
    _require(bool(tokens) and len(tokens) <= 16, "SURVEY_QUERY_INVALID")
    return " AND ".join('"' + token + '"*' for token in tokens)


def _words(value: str) -> list[str]:
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", value).casefold() if not unicodedata.combining(c)
    )
    return re.findall(r"\w+", folded, re.UNICODE)


def _indicator_match(row: dict, query: str) -> bool:
    words = _words(
        " ".join(
            str(row.get(key) or "")
            for key in ("label", "question", "topic", "population", "period")
        )
        + " "
        + row["geography"]["label"]
    )
    return all(any(word.startswith(token) for word in words) for token in _words(query))


class SurveyReads:
    def __init__(self, data: Path):
        try:
            self._initialize(data)
        except ContractViolation:
            raise
        except (ValueError, TypeError, KeyError, OSError, EOFError) as error:
            raise ContractViolation(
                "Survey release validation failed.", code="SURVEY_RELEASE_INVALID"
            ) from error

    def _initialize(self, data: Path):
        self._budget = _Budget()
        root = data / "survey-discovery"
        manifest, self.revision = _manifest(root, self._budget)
        discovery_revision = self.revision
        self.discovery_revision = discovery_revision
        _require(manifest["schema_version"] == "survey-discovery/1")
        _require(manifest["raw_sample_values_retained"] is False)
        _require(manifest["raw_microdata_retained"] is False)
        _require(manifest["semantic_approved"] is False)
        self.studies = {}
        self._publication_owners = {}
        self._ordinals = {}
        for ordinal, row in enumerate(_rows(root / "studies.jsonl.gz", self._budget), 1):
            _require(type(row["study_id"]) is int and row["study_id"] > 0)
            _require(row["semantic_approved"] is False)
            _require(row.get("record_type", "anda_study") == "anda_study")
            key = str(row["study_id"])
            _require(key not in self.studies)
            self.studies[key] = row
            self._ordinals[key] = ordinal
        _require(len(self.studies) == manifest["counts"]["studies"])
        self.anda_study_count = len(self.studies)
        declarations = manifest.get("artifacts", manifest.get("files", {}))
        self.study_artifact_sha256 = declarations["studies.jsonl.gz"]["sha256"]
        self.index = root / "search.sqlite3"
        self.fingerprint = self.index.stat()
        self.uri = self.index.resolve().as_uri() + "?mode=ro&immutable=1"
        self.indicator_rows = defaultdict(list)
        self.indicator_revisions = {}
        for folder in ("survey-indicators", "household-indicators"):
            self._load_indicators(data / folder)
        self.revision = hashlib.sha256(
            json.dumps([self.revision, self.indicator_revisions], sort_keys=True).encode()
        ).hexdigest()
        with self._db() as db:
            self.variable_counts = dict(
                db.execute(
                    "SELECT m.study_id,count(DISTINCT f.definition_id) FROM modules m "
                    "JOIN fields f ON f.schema_id=m.schema_id GROUP BY m.study_id"
                ).fetchall()
            )
        self.families = sorted(
            {r["family_claim"] for r in self.studies.values() if r.get("family_claim")}
        )
        _require(_manifest(root)[1] == discovery_revision, "SURVEY_RELEASE_CHANGED")
        from ops.runtime.published_consumer import PublishedQuestions

        self.published_questions = PublishedQuestions(self)

    def _load_publications(self, root: Path, manifest: dict) -> None:
        declarations = manifest.get("artifacts", manifest.get("files", {}))
        if "publications.json" not in declarations:
            _require(not (root / "publications.json").exists())
            return
        value = _json(root / "publications.json", self._budget)
        _require(value["version"] == "survey-publications/1")
        _require(len(value["items"]) == declarations["publications.json"]["records"])
        for row in value["items"]:
            self._budget.rows += 1
            _require(self._budget.rows <= MAX_ROWS, "SURVEY_ROW_LIMIT")
            key = row["study_id"]
            _require(bool(re.fullmatch(r"publication-[a-f0-9]{24}", key)))
            _require(key not in self.studies and row["record_type"] == "official_publication")
            _require(_official_url(row["study_url"]))
            _require(_official_url(row["publication_url"]))
            _require(isinstance(row["period"], str) and bool(row["period"].strip()))
            # Exact shipped source-adapter recipe; no inferred ANDA identifier.
            expected = (
                "publication-"
                + hashlib.sha256(
                    json.dumps(
                        [row["publication_url"], row["period"]],
                        separators=(",", ":"),
                        ensure_ascii=False,
                    ).encode("utf-8")
                ).hexdigest()[:24]
            )
            _require(key == expected, "SURVEY_PUBLICATION_IDENTITY_INVALID")
            _require(bool(re.fullmatch(r"[a-f0-9]{64}", row["source_sha256"])))
            _require(row["anda_study_id"] is None and row["unbound_anda"] is True)
            _require(row["semantic_approved"] is False)
            self._publication_owners[key] = root.name
            self.studies[key] = {
                **row,
                "title_untrusted": row["title"],
                "family_claim": row["family"],
                "semantic_approved": False,
                "access_status": "published_aggregate_only",
                "unresolved": [
                    "No matching ANDA study identifier verified; publication identity only."
                ],
            }

    def _load_indicators(self, root: Path) -> None:
        if not (root / "manifest.json").exists():
            return
        manifest, revision = _manifest(root, self._budget)
        _require(manifest.get("version", manifest.get("schema_version")) == "survey-indicators/1")
        declarations = manifest.get("artifacts", manifest.get("files", {}))
        bindings = _json(root / "study-bindings.json", self._budget)
        _require(bindings["version"] == "survey-indicators/1")
        _require(
            bindings["registry_sha256"] == self.study_artifact_sha256,
            "SURVEY_REGISTRY_BINDING_MISMATCH",
        )
        bound = set()
        for binding in bindings["bindings"]:
            key = binding["study_id"]
            _require(key in self._ordinals and key not in bound, "SURVEY_STUDY_BINDING_INVALID")
            bound.add(key)
            study = self.studies[key]
            _require(
                type(binding["registry_record_ordinal"]) is int
                and binding["registry_record_ordinal"] == self._ordinals[key]
                and binding["idno"] == study["idno_untrusted"]
                and binding["title"] == study["title_untrusted"]
                and binding["metadata_url"] == study["metadata_url"]
                and json.dumps(binding["registry_provenance"], sort_keys=True, allow_nan=False)
                == json.dumps(study["provenance"], sort_keys=True, allow_nan=False),
                "SURVEY_STUDY_BINDING_INVALID",
            )
        _require(bound == BOUND_STUDIES[root.name], "SURVEY_STUDY_BINDING_SET")
        _require(len(bound) == declarations["study-bindings.json"]["records"])
        self._load_publications(root, manifest)
        # Bound every file consumed by source-specific replay BEFORE its parser runs.
        for name in declarations:
            if name.endswith(".jsonl.gz"):
                count = sum(1 for _ in _rows(root / name, self._budget))
                _require(count == declarations[name]["records"])
            elif name not in {"study-bindings.json", "publications.json"}:
                for _ in _lines(root / name, self._budget):
                    pass
        try:
            if root.name == "survey-indicators":
                from cpdi_source_web.survey_indicators import load_registry

                replayed = load_registry(root)
            else:
                from cpdi_source_web.household_indicators import load_household_indicators

                replayed = load_household_indicators(root)
        except (ValueError, TypeError, KeyError, OSError, EOFError) as error:
            raise ContractViolation(
                "Survey source replay failed.", code="SURVEY_SOURCE_REPLAY_INVALID"
            ) from error
        rows = replayed["rows"]
        _require(isinstance(rows, list))
        _require(len(rows) == declarations["indicators.jsonl.gz"]["records"])
        for row in rows:
            _require(str(row["study_id"]) in self.studies)
            _require(
                str(row["study_id"]) in bound
                or self._publication_owners.get(str(row["study_id"])) == root.name,
                "SURVEY_STUDY_BINDING_INVALID",
            )
            if row["study_id"] in self._publication_owners:
                publication = self.studies[row["study_id"]]
                _require(
                    row["record_type"] == "official_publication"
                    and row["source_url"] == publication["publication_url"]
                    and row["source_sha256"] == publication["source_sha256"]
                    and row["period"] == publication["period"]
                    and row["family"] == publication["family"],
                    "SURVEY_PUBLICATION_SOURCE_MISMATCH",
                )
            _require(type(row["value"]) in (int, float) and math.isfinite(row["value"]))
            _require(
                all(
                    row.get(k)
                    for k in (
                        "indicator_id",
                        "label",
                        "period",
                        "population",
                        "unit",
                        "source_locator",
                    )
                )
            )
            _require(bool(re.fullmatch(r"[a-f0-9]{64}", row["source_sha256"])))
            _require(_official_url(row["source_url"]))
            _require(all(row["geography"].get(k) for k in ("level", "label")))
            self.indicator_rows[str(row["study_id"])].append(row)
        self.indicator_revisions[root.name] = revision
        ids = [r["indicator_id"] for rows in self.indicator_rows.values() for r in rows]
        _require(len(ids) == len(set(ids)))
        _require(_manifest(root)[1] == revision, "SURVEY_RELEASE_CHANGED")

    def _db(self):
        now = self.index.stat()
        _require(
            (now.st_ino, now.st_size, now.st_mtime_ns)
            == (self.fingerprint.st_ino, self.fingerprint.st_size, self.fingerprint.st_mtime_ns),
            "SURVEY_INDEX_CHANGED",
        )
        db = sqlite3.connect(self.uri, uri=True)
        db.row_factory = sqlite3.Row
        # Fail boundedly even for pathological metadata matches.
        budget = [0]

        def progress():
            budget[0] += 1
            return int(budget[0] > 10000)

        db.set_progress_handler(progress, 10000)
        return closing(db)

    def _summary(self, key: str) -> dict:
        row = self.studies[key]
        return {
            "study_id": key,
            "title": row.get("title_untrusted") or "Título no disponible",
            "family": row.get("family_claim"),
            "study_url": row["study_url"],
            "variable_count": self.variable_counts.get(int(key), 0) if key.isdecimal() else 0,
            "record_type": row.get("record_type", "anda_study"),
            "indicator_count": len(self.indicator_rows[key]),
            "semantic_approved": False,
            "access_status": row["access_status"],
            "source_observed_at": row.get("source_observed_at"),
        }

    @staticmethod
    def _bounds(offset: int, limit: int):
        _require(type(offset) is int and 0 <= offset <= 100000)
        _require(type(limit) is int and 1 <= limit <= 100)

    def search(self, query: str = "", family: str = "", offset: int = 0, limit: int = 20):
        self._bounds(offset, limit)
        match = _match(query)
        keys = set(self.studies)
        if match:
            with self._db() as db:
                found = db.execute(
                    "SELECT rowid AS study_id FROM study_search WHERE study_search MATCH ? "
                    "UNION SELECT m.study_id FROM variable_search v "
                    "JOIN variables d ON d.rowid=v.rowid JOIN fields f "
                    "ON f.definition_id=d.definition_id JOIN modules m ON m.schema_id=f.schema_id "
                    "WHERE variable_search MATCH ?",
                    (match, match),
                ).fetchall()
            keys = {str(r[0]) for r in found}
            keys.update(
                key
                for key, rows in self.indicator_rows.items()
                if any(_indicator_match(row, query) for row in rows)
            )
        ordered = sorted(
            (key for key in keys if not family or self.studies[key].get("family_claim") == family),
            key=lambda k: (-len(self.indicator_rows[k]), -int(k) if k.isdecimal() else 0, k),
        )
        return {
            "version": "survey-discovery/1",
            "registry_revision": self.revision,
            "items": [self._summary(k) for k in ordered[offset : offset + limit]],
            "total": len(ordered),
            "offset": offset,
            "limit": limit,
            "families": self.families,
            "anda_study_count": self.anda_study_count,
        }

    def _study(self, study_id: str):
        if study_id not in self.studies:
            raise NotFound("Survey study was not found.", code="SURVEY_NOT_FOUND")

    def get(self, study_id: str, query: str = "", offset: int = 0, limit: int = 100):
        self._bounds(offset, limit)
        self._study(study_id)
        match = _match(query)
        if not study_id.isdecimal():
            return {
                "version": "survey-discovery/1",
                "registry_revision": self.revision,
                "study": {**self.studies[study_id], **self._summary(study_id)},
                "variables": [],
                "total": 0,
                "offset": offset,
                "limit": limit,
            }
        sql = (
            " FROM modules m JOIN fields f ON f.schema_id=m.schema_id "
            "JOIN variables v ON v.definition_id=f.definition_id WHERE m.study_id=?"
        )
        params = [int(study_id)]
        if match:
            sql += (
                " AND v.rowid IN (SELECT rowid FROM variable_search WHERE variable_search MATCH ?)"
            )
            params.append(match)
        with self._db() as db:
            total = db.execute("SELECT count(*)" + sql, params).fetchone()[0]
            rows = db.execute(
                "SELECT m.module_id,m.name AS module,v.definition_id,v.code,v.label,f.position"
                + sql
                + " ORDER BY m.module_id,f.position LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        return {
            "version": "survey-discovery/1",
            "registry_revision": self.revision,
            "study": {**self.studies[study_id], **self._summary(study_id)},
            "variables": [dict(r) for r in rows],
            "total": total,
            "offset": offset,
            "limit": limit,
        }

    def published_catalog(self, query):
        return self.published_questions.catalog(query)

    def published_snapshot(self, request):
        return self.published_questions.snapshot(request)

    def consumer_snapshot(self, request):
        """Select a closed reviewed topic from the already source-replayed release."""
        from cpdi_contracts import canonical_json_dumps, canonical_json_hash
        from cpdi_contracts.consumer_briefs import (
            CARE_SHEET,
            CARE_STUDY_ID,
            ConsumerCareRequest,
            ConsumerCareSnapshot,
        )

        request = ConsumerCareRequest.model_validate(request)
        self._study(CARE_STUDY_ID)
        wanted = request.cells()
        selected = [
            row
            for row in self.indicator_rows[CARE_STUDY_ID]
            if row.get("geographic_scope") == request.annex
            and row.get("source_locator", {}).get("sheet") == CARE_SHEET
            and row.get("source_locator", {}).get("cell") in wanted
        ]
        _require(
            len(selected) == len(wanted)
            and len({row["source_locator"]["cell"] for row in selected}) == len(wanted),
            "CONSUMER_BRIEF_CELLS_UNAVAILABLE",
        )
        by_cell = {row["source_locator"]["cell"]: row for row in selected}
        cells_json = [canonical_json_dumps(by_cell[cell]) for cell in wanted]
        try:
            return ConsumerCareSnapshot(
                registry_revision=self.revision,
                indicator_revision=self.indicator_revisions["survey-indicators"],
                cells_json=cells_json,
                cells_sha256=canonical_json_hash(cells_json),
            )
        except (ValueError, KeyError):
            raise ContractViolation(
                "Selected published cells failed verification.",
                code="CONSUMER_BRIEF_CELLS_INVALID",
            ) from None

    def indicators(self, study_id: str, offset: int = 0, limit: int = 100, query: str = ""):
        self._bounds(offset, limit)
        self._study(study_id)
        _match(query)
        rows = self.indicator_rows[study_id]
        has_estimates = bool(rows)
        if query.strip():
            rows = [row for row in rows if _indicator_match(row, query)]
        return {
            "version": "survey-indicators/1",
            "study_id": study_id,
            "items": rows[offset : offset + limit],
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "status": "published_estimates"
            if rows
            else ("no_matching_estimates" if has_estimates else "not_materialized"),
            "source_revisions": self.indicator_revisions,
            "limitations": [
                "Published estimation domains only; no municipality inference.",
                "No cross-survey person linkage or sample-based population estimates.",
            ],
        }
