"""Derive operator evidence for serving capabilities from the composed producers.

Sources, bounds and meaning contracts come from the producers' own constants and
the hash-verified ontology registry; runs come from their retained receipts. The
index reports observations only: it approves nothing and never unblocks serving.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from cpdi_contracts import ContractViolation, DependencyUnavailable, canonical_json_hash
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS, GEO_LAYER_IDS
from cpdi_contracts.opportunities import SOURCES as BUYER_SOURCES
from cpdi_contracts.profile_briefs import PROFILE_CAPABILITY, PROJECTIONS
from cpdi_contracts.source_operations import CAPABILITY_BINDINGS
from cpdi_source_socrata import (
    BUYER_DISCOVERY_VERSION,
    COMPANY_LOOKUP_URL,
    COMPANY_LOOKUP_VERSION,
    DECISION_RECIPE_VERSION,
    DECISION_RECIPES,
    company_directory as directory,
)
from cpdi_source_web import (
    OFAC_ALT_URL,
    OFAC_ORGANIZATION_VERSION,
    OFAC_SDN_URL,
    UN_CONSOLIDATED_URL,
)
from ops.runtime import (
    company_directory as directory_runtime,
    decision_reads as decision_runtime,
    opportunity_reads as buyer_runtime,
    organization_reads as organization_runtime,
    survey_reads as survey_runtime,
)
from ops.runtime.dane_source_operations import VERIFIED as DANE_VERIFIED, dane_runtime
from ops.runtime.geo_source_operations import geo_meaning_contract, geo_runtime

_SAFE_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,119}$")
_STATUS_BYTES = 64 * 1024
_ONTOLOGY_KINDS = (
    ("mappings", "projection_mapping"),
    ("source_extensions", "source_extension"),
    ("source_semantic_contracts", "source_semantic_contract"),
)


def _url_identity(url: str) -> str:
    parts = urlsplit(url)
    return parts.netloc + parts.path


def _socrata_identity(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.netloc}:{Path(parts.path).stem}"


def _code(value) -> str:
    return value if isinstance(value, str) and _SAFE_CODE.fullmatch(value) else "RUN_FAILED"


def _gate(gate, state, code, detail):
    return {"gate": gate, "state": state, "code": code, "detail": detail}


def _duration(seconds: float) -> str:
    hours = int(seconds // 3600)
    return f"{hours} h" if hours else f"{max(1, int(seconds // 60))} min"


def _bounds(*items):
    return [{"name": name, "value": int(value), "unit": unit} for name, value, unit in items]


_ORGANIZATION_BOUNDS = (("storage_budget", organization_runtime.STORAGE_BUDGET, "bytes"),)
_PRODUCERS = {
    "organization_lookup": {
        "used": (COMPANY_LOOKUP_VERSION,),
        "sources": (
            (
                _socrata_identity(COMPANY_LOOKUP_URL),
                "Sociedades reportadas a Supersociedades",
                COMPANY_LOOKUP_VERSION,
            ),
        ),
        "bounds": (
            ("max_response_bytes", organization_runtime.LOOKUP_MAX_BYTES, "bytes"),
            ("retention_seconds", organization_runtime.LOOKUP_TTL_SECONDS, "seconds"),
            *_ORGANIZATION_BOUNDS,
        ),
        "store": "organizations",
        "ttl": organization_runtime.LOOKUP_TTL_SECONDS,
    },
    "organization_screening": {
        "used": (OFAC_ORGANIZATION_VERSION, organization_runtime.UN_SCREENING_VERSION),
        "sources": (
            (_url_identity(OFAC_SDN_URL), "Lista SDN de OFAC", OFAC_ORGANIZATION_VERSION),
            (
                _url_identity(OFAC_ALT_URL),
                "Alias de la lista SDN de OFAC",
                OFAC_ORGANIZATION_VERSION,
            ),
            (
                _url_identity(UN_CONSOLIDATED_URL),
                "Lista consolidada del Consejo de Seguridad de la ONU",
                organization_runtime.UN_SCREENING_VERSION,
            ),
        ),
        "bounds": (
            ("max_source_bytes", organization_runtime.MAX_BYTES, "bytes"),
            ("source_timeout", organization_runtime.SCREENING_SOURCE_SECONDS, "seconds"),
            ("check_timeout", organization_runtime.SCREENING_BUDGET_SECONDS, "seconds"),
            ("retention_seconds", organization_runtime.SCREENING_TTL_SECONDS, "seconds"),
            *_ORGANIZATION_BOUNDS,
        ),
        "store": "organizations",
        "ttl": organization_runtime.SCREENING_TTL_SECONDS,
    },
    "company_directory": {
        "used": (directory.VERSION, directory.RUES_VERSION),
        "sources": (
            (directory.SOURCE_ID, "Directorio de sociedades de Supersociedades", directory.VERSION),
            (directory.RUES_SOURCE_ID, "Registro Único Empresarial (RUES)", directory.RUES_VERSION),
        ),
        "bounds": (
            ("max_rows", directory.MAX_ROWS, "rows"),
            ("max_bytes", directory.MAX_BYTES, "bytes"),
            ("refresh_timeout", directory_runtime.REFRESH_SECONDS, "seconds"),
            ("rues_max_rows", directory.RUES_MAX_ROWS, "rows"),
            ("rues_max_bytes", directory.RUES_MAX_BYTES, "bytes"),
            ("rues_refresh_timeout", directory.RUES_SECONDS, "seconds"),
        ),
        "store": "company-directory",
        "ttl": 604_800,
    },
    "buyer_discovery": {
        "used": (BUYER_DISCOVERY_VERSION,),
        "sources": tuple(
            (
                f"www.datos.gov.co:{dataset}",
                {
                    "plans": "Planes anuales de adquisiciones (SECOP II)",
                    "processes": "Procesos de contratación (SECOP II)",
                    "contracts": "Contratos registrados (SECOP II)",
                }[stage],
                BUYER_DISCOVERY_VERSION,
            )
            for stage, dataset in BUYER_SOURCES.items()
        ),
        "bounds": (
            ("max_response_bytes", buyer_runtime.MAX_BYTES, "bytes"),
            ("fill_timeout", buyer_runtime.FILL_SECONDS, "seconds"),
            ("retention_seconds", buyer_runtime.TTL, "seconds"),
            ("minimum_free_bytes", buyer_runtime.MIN_FREE_BYTES, "bytes"),
        ),
        "store": "buyer-discovery",
        "ttl": buyer_runtime.TTL,
    },
    "decision_reads": {
        "used": (),
        "sources": tuple(
            (
                f"www.datos.gov.co:{dataset}",
                " · ".join(r.title for r in DECISION_RECIPES.values() if r.dataset_id == dataset),
                DECISION_RECIPE_VERSION,
            )
            for dataset in sorted({r.dataset_id for r in DECISION_RECIPES.values()})
        ),
        "bounds": (
            ("max_response_bytes", decision_runtime.MAX_BYTES, "bytes"),
            ("retention_seconds", decision_runtime.TTL, "seconds"),
            ("stale_transport_fallback", decision_runtime.STALE_LIMIT, "seconds"),
            ("storage_budget", decision_runtime.STORAGE_BUDGET, "bytes"),
        ),
        "store": "decisions",
        "ttl": decision_runtime.TTL,
    },
    "survey_reads": {
        "used": (),
        "sources": (),
        "bounds": (
            ("max_artifact_bytes", survey_runtime.MAX_ARTIFACT_BYTES, "bytes"),
            ("max_release_bytes", survey_runtime.MAX_RELEASE_BYTES, "bytes"),
            ("max_rows", survey_runtime.MAX_ROWS, "rows"),
        ),
        "store": None,
        "ttl": None,
    },
}


class SourceOperationsIndex:
    """Read-only operator view over producers composed in this API process."""

    def __init__(
        self,
        *,
        organization_reads=None,
        company_directory=None,
        directory_schema_probes=None,
        opportunity_reads=None,
        decision_reads=None,
        survey_reads=None,
        ontology_coverage=None,
        city_geo=None,
        dane_profiles=None,
        now=time.time,
    ):
        self._services = {
            "organization_lookup": organization_reads,
            "organization_screening": organization_reads,
            "company_directory": company_directory,
            "buyer_discovery": opportunity_reads,
            "decision_reads": decision_reads,
            "survey_reads": survey_reads,
        }
        self._city_geo = city_geo
        self._dane_profiles = dane_profiles
        self._ontology = ontology_coverage
        self._now = now
        self.directory_schema_probes = directory_schema_probes

    # Meaning contracts
    def _entries(self):
        if self._ontology is None:
            raise ContractViolation(
                "The ontology registry is not configured.", code="SOURCE_INDEX_UNAVAILABLE"
            )
        from ops.runtime.source_generations import directory_meaning_contract

        for layer_id in GEO_LAYER_IDS:
            yield "source_semantic_contract", geo_meaning_contract(layer_id)
        mappings = self._ontology.mappings
        yield "source_extension", directory_meaning_contract()
        for key, kind in _ONTOLOGY_KINDS:
            for entry in mappings.get(key, []):
                if entry["mapping_id"] == directory.VERSION:
                    if entry != directory_meaning_contract():
                        raise ContractViolation(
                            "Directory contract conflicts with code.", code="SOURCE_INDEX_INVALID"
                        )
                    continue
                yield kind, entry

    def _used(self, capability_id):
        if capability_id == PROFILE_CAPABILITY:
            return {f"dane-aggregate:{key}" for key in PROJECTIONS}
        if capability_id in GEO_CAPABILITY_IDS:
            return {capability_id}
        used = set(_PRODUCERS[capability_id]["used"])
        if capability_id == "decision_reads":
            # Recipe projections are the reviewed mappings over the recipe datasets.
            datasets = {source for source, _role, _version in self._sources(capability_id)}
            used |= {
                entry["mapping_id"]
                for kind, entry in self._entries()
                if kind == "projection_mapping" and entry.get("source_identity") in datasets
            }
        return used

    def _sources(self, capability_id):
        if capability_id != "survey_reads":
            return _PRODUCERS[capability_id]["sources"]
        reads = self._services["survey_reads"]
        if reads is None:
            return ()
        return (
            ("dane:survey-discovery", "Catálogo retenido de encuestas del DANE", reads.revision),
            *(
                (f"dane:{name}", "Estimaciones publicadas retenidas del DANE", revision)
                for name, revision in sorted(reads.indicator_revisions.items())
            ),
        )

    def meaning_contracts(self):
        users = {capability_id: self._used(capability_id) for capability_id in CAPABILITY_BINDINGS}
        contracts = []
        for kind, entry in self._entries():
            mapping_id = entry["mapping_id"]
            contracts.append(
                {
                    "mapping_id": mapping_id,
                    "kind": kind,
                    "source_identity": entry["source_identity"],
                    "status": str(entry.get("status") or entry.get("state") or "unstated")[:120],
                    "contract_sha256": canonical_json_hash(entry),
                    "facets": _facets(entry),
                    "used_by": sorted(
                        capability for capability, used in users.items() if mapping_id in used
                    ),
                }
            )
        return contracts

    def raw_contract(self, mapping_id):
        for _kind, entry in self._entries():
            if entry["mapping_id"] == mapping_id:
                return entry
        raise ContractViolation("Meaning contract not found.", code="MEANING_CONTRACT_NOT_FOUND")

    def ontology_version(self):
        return canonical_json_hash(list(self._entries())) if self._ontology else "0" * 64

    def profile_contracts(self):
        """The exact thirteen reviewed DANE extensions, selected by mapping identity."""

        used = self._used(PROFILE_CAPABILITY)
        try:
            values = [
                entry
                for kind, entry in self._entries()
                if kind == "source_extension" and entry["mapping_id"] in used
            ]
        except ContractViolation:
            values = []
        if len(values) != len(used) or {entry["mapping_id"] for entry in values} != used:
            raise DependencyUnavailable(
                "Reviewed DANE meaning contracts are unavailable.",
                code="PROFILE_BRIEF_SOURCE_UNAVAILABLE",
            )
        return values

    def confirm_profile_restore(self, observed):
        """Inside the decision fence: a fresh positive proof equal to the one reviewed."""

        fresh = self.capability(PROFILE_CAPABILITY)
        if (
            observed is None
            or fresh["index_sha256"] != observed.index_sha256
            or not any(
                gate["gate"] == "schema"
                and gate["state"] == "passed"
                and gate["code"] == DANE_VERIFIED
                for gate in fresh["gates"]
            )
        ):
            raise ContractViolation(
                "A fresh verification of the retained DANE projection is required.",
                code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED",
            )

    async def probe_directory_schema(self, context):
        if self.directory_schema_probes is None:
            raise ContractViolation(
                "Directory schema probing is unavailable.", code="SOURCE_MONITOR_UNAVAILABLE"
            )
        return await self.directory_schema_probes.execute(context)

    async def revalidate_schema(self, capability_id, incidents, context=None):
        if capability_id in GEO_CAPABILITY_IDS:
            from ops.runtime.geo_integrity import revalidate_geo_integrity

            return await revalidate_geo_integrity(
                self._city_geo,
                capability_id,
                incidents,
                lambda: datetime.fromtimestamp(self._now(), UTC),
            )
        if capability_id == "company_directory" and self.directory_schema_probes is not None:
            return await self.directory_schema_probes.revalidate(context, incidents)
        if capability_id != "buyer_discovery" or self._services[capability_id] is None:
            raise ContractViolation(
                "Schema verification is unavailable.", code="CAPABILITY_RESTORE_EVIDENCE_REQUIRED"
            )
        from ops.runtime.source_drift import revalidate_buyer_schema

        return await revalidate_buyer_schema(self._services[capability_id], incidents)

    def confirm_geo_restore(self, proof):
        from ops.runtime.geo_integrity import confirm_geo_integrity

        confirm_geo_integrity(self._city_geo, proof)

    # Capabilities
    def _runs(self, capability_id):
        producer = _PRODUCERS[capability_id]
        service = self._services[capability_id]
        if service is None or producer["store"] is None:
            return [], None
        if producer["store"] == "company-directory":
            return self._directory_runs(service), None
        snapshot = service.cache.operations_snapshot(self._now())
        if producer["store"] == "buyer-discovery":
            free_bytes = getattr(service, "free_bytes", None)
            if callable(free_bytes):
                snapshot["free_bytes"] = free_bytes()
            elif hasattr(service.cache, "path"):
                snapshot["free_bytes"] = shutil.disk_usage(service.cache.path.parent).free
        runs = [
            {
                "run_id": item["run_id"][:200],
                "store": producer["store"],
                "started_at": datetime.fromtimestamp(item["started"], UTC).isoformat(),
                "status": "running"
                if item["status"] == "running"
                else "succeeded"
                if item["status"] == "succeeded"
                else "failed",
                "code": None
                if item["status"] in {"running", "succeeded"}
                else _code(item["status"]),
                "retained_bytes": item["bytes"] if item["status"] == "succeeded" else None,
            }
            for item in snapshot["recent"]
            # Probe attempts count against budgets but are not accepted data reads.
            if not item["run_id"].startswith("buyer-schema-probe-")
        ]
        return runs, snapshot

    @staticmethod
    def _status_file(path: Path):
        try:
            if path.is_symlink() or path.stat().st_size > _STATUS_BYTES:
                return None
            value = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    def _directory_runs(self, service):
        runs = []
        for name, source in (
            ("refresh-status.json", directory.SOURCE_ID),
            ("rues-refresh-status.json", directory.RUES_SOURCE_ID),
        ):
            status = self._status_file(Path(service.root) / name)
            if source == directory.SOURCE_ID and getattr(service, "catalog", None) is not None:
                try:
                    accepted = service.accepted_store()
                    if accepted.path != service.store.path:
                        retained = accepted.snapshot()
                        # After adoption refresh-status describes the mutable staging
                        # buffer. Only the catalog-selected immutable bytes can say
                        # what is currently served.
                        status = {
                            **retained,
                            "status": "pass",
                            "run_id": f"accepted:{source}:{retained['revision_id']}",
                        }
                except (ContractViolation, OSError, ValueError):
                    status = {
                        "status": "failed",
                        "checked_at": datetime.fromtimestamp(self._now(), UTC).isoformat(),
                        "safe_code": "SOURCE_GENERATION_UNAVAILABLE",
                        "run_id": "accepted:supersoc-unavailable",
                    }
            moment = status and (status.get("observed_at") or status.get("checked_at"))
            if not status or not isinstance(moment, str):
                continue
            try:
                started = datetime.fromisoformat(moment)
            except ValueError:
                continue
            passed = status.get("status") == "pass"
            runs.append(
                {
                    "run_id": str(
                        status.get("run_id") or f"{source}:{status.get('revision_id', 'latest')}"
                    )[:200],
                    "store": "company-directory",
                    "started_at": started.isoformat(),
                    "status": "succeeded" if passed else "failed",
                    "code": None if passed else _code(status.get("safe_code")),
                    "retained_bytes": status.get("source_bytes") if passed else None,
                }
            )
        return sorted(runs, key=lambda item: item["started_at"], reverse=True)

    def _gates(self, capability_id, runs, snapshot):
        producer = _PRODUCERS[capability_id]
        if self._services[capability_id] is None:
            return [
                _gate(name, "not_evaluated", "NOT_CONFIGURED", "No configurado en este despliegue.")
                for name in ("schema", "freshness", "budget")
            ]
        if capability_id == "survey_reads":
            return [
                _gate(
                    "schema",
                    "passed",
                    "RELEASE_MANIFEST_VERIFIED",
                    "Manifiestos y hashes de la publicación verificados al iniciar.",
                ),
                _gate(
                    "freshness",
                    "not_evaluated",
                    "STATIC_RELEASE",
                    "Publicación retenida; su vigencia se declara por versión.",
                ),
                _gate(
                    "budget",
                    "not_evaluated",
                    "STATIC_RELEASE",
                    "Lectura local acotada; sin consultas a la fuente.",
                ),
            ]
        finished = [run for run in runs if run["status"] != "running"]
        if any(run["code"] == "SOURCE_GENERATION_UNAVAILABLE" for run in finished):
            schema = _gate(
                "schema",
                "failed",
                "SOURCE_GENERATION_UNAVAILABLE",
                "La generación publicada no superó su verificación.",
            )
        elif not finished:
            schema = _gate("schema", "not_evaluated", "NO_RUNS_RECORDED", "Sin ejecuciones.")
        elif finished[0]["code"] and re.search(r"SCHEMA|DRIFT", finished[0]["code"]):
            schema = _gate(
                "schema", "failed", finished[0]["code"], "La última lectura detectó un cambio."
            )
        elif finished[0]["status"] == "succeeded":
            schema = _gate(
                "schema", "passed", "LAST_RUN_ACCEPTED", "La última lectura cumplió el contrato."
            )
        else:
            schema = _gate(
                "schema", "attention", "LAST_RUN_FAILED", "La última lectura no se completó."
            )
        succeeded = [run for run in finished if run["status"] == "succeeded"]
        if not succeeded:
            freshness = _gate(
                "freshness", "not_evaluated", "NO_ACCEPTED_RUN", "Sin lectura aceptada retenida."
            )
        else:
            age = self._now() - datetime.fromisoformat(succeeded[0]["started_at"]).timestamp()
            freshness = (
                _gate(
                    "freshness",
                    "passed",
                    "WITHIN_RETENTION",
                    f"Última lectura aceptada hace {_duration(age)}.",
                )
                if age <= producer["ttl"]
                else _gate(
                    "freshness",
                    "attention",
                    "OLDER_THAN_RETENTION",
                    f"Última lectura aceptada hace {_duration(age)}; se consultará de nuevo.",
                )
            )
        if snapshot is None:
            budget = _gate(
                "budget",
                "not_evaluated",
                "PER_RUN_BOUNDS_ONLY",
                "Límites fijos por ejecución; sin contador diario.",
            )
        else:
            used = snapshot["attempts_last_day"]
            if "free_bytes" in snapshot:
                remaining = snapshot["free_bytes"] - buyer_runtime.MIN_FREE_BYTES
                exhausted = remaining < buyer_runtime.FILL_RESERVATION
                near = remaining < 10 * buyer_runtime.FILL_RESERVATION
            else:
                storage = {name: value for name, value, _ in producer["bounds"]}["storage_budget"]
                exhausted = snapshot["reserved_bytes"] >= storage
                near = snapshot["reserved_bytes"] >= 0.9 * storage
            if exhausted:
                budget = _gate(
                    "budget", "failed", "SOURCE_BUDGET_REACHED", "Sin espacio para nuevas lecturas."
                )
            elif near:
                budget = _gate(
                    "budget", "attention", "SOURCE_BUDGET_NEAR", "Poco espacio para evidencia."
                )
            else:
                budget = _gate(
                    "budget", "passed", "WITHIN_BUDGET", f"{used} intentos de lectura en 24 h."
                )
        return [schema, freshness, budget]

    def capability(self, capability_id):
        if capability_id == PROFILE_CAPABILITY:
            try:
                contracts = self.profile_contracts()
            except DependencyUnavailable:
                contracts = None
            return dane_runtime(self._dane_profiles, contracts)
        if capability_id in GEO_CAPABILITY_IDS:
            return geo_runtime(capability_id, self._city_geo)
        if capability_id not in CAPABILITY_BINDINGS:
            raise ContractViolation("Capability not found.", code="CAPABILITY_NOT_FOUND")
        producer = _PRODUCERS[capability_id]
        runs, snapshot = self._runs(capability_id)
        sources = self._sources(capability_id)
        used = self._used(capability_id)
        identities = {source for source, _role, _version in sources}
        contracts = [
            {
                "mapping_id": entry["mapping_id"],
                "contract_sha256": canonical_json_hash(entry),
                "kind": kind,
                "status": str(entry.get("status") or entry.get("state") or "unstated")[:120],
                "used": entry["mapping_id"] in used,
            }
            for kind, entry in (self._entries() if self._ontology is not None else ())
            if entry["mapping_id"] in used or entry.get("source_identity") in identities
        ]
        value = {
            "capability_id": capability_id,
            "configured": self._services[capability_id] is not None,
            "sources": [
                {"source_identity": source, "role": role, "version": version}
                for source, role, version in sources
            ],
            "budgets": _bounds(*producer["bounds"]),
            "runs": runs[:20],
            "run_store_shared_with": sorted(
                other
                for other, item in _PRODUCERS.items()
                if other != capability_id
                and producer["store"] is not None
                and item["store"] == producer["store"]
            ),
            "contracts": contracts[:40],
            "gates": self._gates(capability_id, runs, snapshot),
        }
        return {
            **value,
            "observed_at": datetime.now(UTC).isoformat(),
            "index_sha256": canonical_json_hash(value),
        }


def _texts(values, limit=20):
    return [str(item)[:300] for item in values if item is not None and str(item).strip()][:limit]


def _facets(entry):
    """Normalize a registry entry into reviewable facets without inventing meaning."""

    warnings = [str(item)[:2000] for item in entry.get("warnings", []) if str(item).strip()][:40]
    fields = [item for item in entry.get("fields", []) if isinstance(item, dict)]

    def mentioning(*words):
        pattern = re.compile(r"\b(?:" + "|".join(words) + ")", re.IGNORECASE)
        return _texts(warning for warning in warnings if pattern.search(warning))

    evidence = []
    for item in entry.get("evidence_receipts", []) or []:
        if isinstance(item, dict):
            evidence.append(
                {
                    "label": str(item.get("id") or item.get("url") or "recibo")[:300],
                    "url": item["url"][:1000]
                    if isinstance(item.get("url"), str) and item["url"].startswith("https://")
                    else None,
                    "sha256": item["sha256"]
                    if isinstance(item.get("sha256"), str)
                    and re.fullmatch(r"[a-f0-9]{64}", item["sha256"])
                    else None,
                }
            )
    for url in entry.get("documentation", []) or []:
        if isinstance(url, str) and url.startswith("https://"):
            evidence.append({"label": "Documentación", "url": url[:1000], "sha256": None})
    join = entry.get("join") if isinstance(entry.get("join"), dict) else {}
    return {
        "grain": str(entry["grain"])[:2000] if entry.get("grain") else None,
        "units": [
            {
                "field": str(item.get("source", ""))[:300] or "campo",
                "target": str(item.get("target", ""))[:300],
                "unit": str(item["unit"])[:300] if item.get("unit") else None,
            }
            for item in fields
        ][:60],
        "universe": _texts([entry.get("statistical_scope"), entry.get("serving_scope")])
        or mentioning("UNIVERSE", "UNIVERSO", "COVERAGE"),
        "crosswalk": _texts(
            [
                entry.get("cardinality"),
                entry.get("join_scope"),
                entry.get("join_policy") if isinstance(entry.get("join_policy"), str) else None,
                *(f"{key}: {value}" for key, value in join.items()),
            ]
        )
        or mentioning("JOIN", "CROSSWALK", "CRUCE"),
        "partition": _texts([entry.get("scope"), entry.get("global_key_uniqueness")])
        or mentioning("PARTITION", "PARTICI"),
        "time_basis": _texts(
            [entry.get("time_basis")]
            + [
                f"{item.get('source')}: {item.get('rule')}"
                for item in fields
                if re.search(r"period|year|a_o|date|fecha|time", str(item.get("source", "")), re.I)
            ]
        )
        or mentioning("PERIOD", "DATE", "YEAR", "FECHA", "AÑO"),
        "evidence": evidence[:20],
        "warnings": warnings,
    }
