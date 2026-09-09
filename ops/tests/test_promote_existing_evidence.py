from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pyarrow as pa
import pytest

from cpdi_api import ActivationConfig
from cpdi_contracts import (
    ContractViolation,
    HashRef,
    LakeSnapshotRef,
    canonical_json_dumps,
    logical_type_to_arrow,
)
from cpdi_metrics import P15_APPROVED_VIEWS
from cpdi_orchestration import runtime_table_contracts
from cpdi_query import production_approved_query_registry

ROOT = Path(__file__).resolve().parents[2]
TOOL_PATH = ROOT / "ops/kubernetes/promote-existing-evidence.py"
PROFILE = ROOT / "releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz"
GEOGRAPHY = ROOT / "releases/native_stack_r1/data/geography/divipola-observed-2024-12-30.json"
DANE_EVIDENCE = ROOT / "releases/native_stack_r1/data/dane-market-profile-evidence.json"
OLD_RELEASE = "sha-d94311a28b4b41e02bbce4231f1170c7a2b4360f"
MATERIALIZATION_ID = "company-materialization-existing"
ENTITY_ID = "entity-existing"
REVISIONS = ["revision-company-financial", "revision-company-procurement"]


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("promote_existing_evidence", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


TOOL = _load_tool()


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json_dumps(payload), encoding="utf-8")


def _table(columns: tuple[str, ...] | list[str], rows: list[dict[str, Any]]) -> pa.Table:
    return pa.table({name: pa.array([row.get(name) for row in rows]) for name in columns})


class FakeReader:
    def __init__(
        self,
        contracts: dict[str, Any],
        snapshots: dict[str, LakeSnapshotRef],
    ) -> None:
        self.contracts = contracts
        self.snapshots = snapshots
        self.schemas = {
            name: pa.schema(
                [
                    pa.field(
                        column.name,
                        pa.list_(pa.string())
                        if column.logical_type == "list<string>"
                        else logical_type_to_arrow(column.logical_type),
                        # DuckDB result schemas can mark required columns nullable.
                        nullable=True,
                    )
                    for column in contract.columns
                ]
            )
            for name, contract in contracts.items()
        }
        physical_types = {
            "string": "VARCHAR",
            "json": "VARCHAR",
            "sha256": "VARCHAR",
            "list<string>": "VARCHAR[]",
            "int64": "BIGINT",
            "integer": "BIGINT",
            "float64": "DOUBLE",
            "float": "DOUBLE",
            "double": "DOUBLE",
            "boolean": "BOOLEAN",
            "date": "DATE",
            "timestamp": "TIMESTAMP",
            "datetime": "TIMESTAMP",
        }
        self.physical_schemas = {
            name: [
                {
                    "column_name": column.name,
                    "data_type": physical_types[column.logical_type],
                    "is_nullable": "YES" if column.nullable else "NO",
                }
                for column in contract.columns
            ]
            for name, contract in contracts.items()
        }
        self.null_counts: dict[str, dict[str, int]] = {}
        self.scoped_rows: dict[str, list[dict[str, Any]]] = {
            "gold.company_counterparty_entity_profiles": [
                {
                    "entity_id": ENTITY_ID,
                    "review_status": "approved",
                    "source_revision_ids": REVISIONS,
                }
            ],
            "gold.company_counterparty_entity_relationships": [{}],
            "gold.company_counterparty_match_candidates": [
                {
                    "review_status": "review_required",
                    "promotion_status": "not_promoted",
                    "auto_usable": False,
                    "source_revision_ids": REVISIONS,
                }
            ],
            "gold.company_counterparty_financial_observations": [{}],
            "gold.company_counterparty_procurement_observations": [],
            "gold.company_counterparty_review_signals": [
                {"review_status": "review_required", "source_revision_ids": REVISIONS}
            ],
            "gold.company_counterparty_composite_lineage": [{"source_revision_ids": REVISIONS}],
        }

    def current_snapshot(self, table_name: str) -> LakeSnapshotRef:
        return self.snapshots[table_name]

    def execute_arrow_bounded(
        self,
        sql: str,
        parameters: list[object] | tuple[object, ...] = (),
        *,
        timeout_seconds: int,
    ) -> pa.Table:
        assert timeout_seconds == 15
        normalized = " ".join(sql.split())
        if "FROM information_schema.columns" in normalized:
            assert "table_catalog = 'lake'" in normalized
            assert "table_schema = ? AND table_name = ?" in normalized
            assert normalized.endswith("ORDER BY ordinal_position LIMIT ?")
            schema, name, limit = parameters
            table = f"{schema}.{name}"
            assert limit == len(self.contracts[table].columns) + 1
            return _table(
                ["column_name", "data_type", "is_nullable"],
                self.physical_schemas[table][:limit],
            )
        if "WHERE materialization_id = ?" in normalized:
            assert tuple(parameters) == (MATERIALIZATION_ID,)
        table_name = next((name for name in TOOL.GOLD_TABLES if f"FROM {name}" in normalized), None)
        assert table_name is not None, normalized
        if "LIMIT 0" in normalized:
            return pa.Table.from_batches([], schema=self.schemas[table_name])
        if normalized.startswith("SELECT count(*) FILTER"):
            required = [
                column.name for column in self.contracts[table_name].columns if not column.nullable
            ]
            if table_name in TOOL.MATERIALIZATION_TABLES:
                assert normalized.endswith("WHERE materialization_id = ?")
            else:
                assert not parameters
            return pa.table(
                {name: [self.null_counts.get(table_name, {}).get(name, 0)] for name in required}
            )
        if "count(*) AS row_count" in normalized:
            return pa.table({"row_count": [len(self.scoped_rows[table_name])]})
        if normalized == ("SELECT DISTINCT source_revision_ids, status FROM gold.quality_profiles"):
            return pa.table({"source_revision_ids": [REVISIONS], "status": ["pass"]})
        if normalized.startswith("SELECT DISTINCT source_revision_id, quality_status"):
            rows = (
                []
                if table_name == "gold.company_counterparty_procurement_observations"
                else [{"source_revision_id": REVISIONS[0], "quality_status": "pass"}]
            )
            return _table(("source_revision_id", "quality_status"), rows)
        if normalized.startswith("SELECT entity_id, review_status, source_revision_ids"):
            return _table(
                ("entity_id", "review_status", "source_revision_ids"),
                self.scoped_rows[table_name],
            )
        if normalized.startswith(
            "SELECT review_status, promotion_status, auto_usable, source_revision_ids"
        ):
            return _table(
                ("review_status", "promotion_status", "auto_usable", "source_revision_ids"),
                self.scoped_rows[table_name],
            )
        if normalized.startswith("SELECT review_status, source_revision_ids"):
            return _table(("review_status", "source_revision_ids"), self.scoped_rows[table_name])
        if normalized.startswith("SELECT source_revision_ids"):
            return _table(("source_revision_ids",), self.scoped_rows[table_name])

        registry = production_approved_query_registry()
        definition = next(
            item
            for item in registry.query_registry.list()
            if item.allowed_view_names == (table_name,)
            and item.approved_query_id in TOOL.COMPANY_QUERY_IDS
        )
        count = len(self.scoped_rows[table_name])
        return _table(tuple(definition.result_columns), [{} for _ in range(count)])


class ReaderContext(AbstractContextManager[FakeReader]):
    def __init__(self, reader: FakeReader) -> None:
        self.reader = reader

    def __enter__(self) -> FakeReader:
        return self.reader

    def __exit__(self, *args: object) -> None:
        del args


class FakeReaderFactory:
    def __init__(self, reader: FakeReader) -> None:
        self.reader = reader

    def open(self, *args: object, **kwargs: object) -> ReaderContext:
        del args, kwargs
        return ReaderContext(self.reader)


class FakePromotionService:
    def __init__(self, work_dir: Path) -> None:
        self.work_dir = work_dir
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def run_stage(self, stage: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((stage, payload))
        assert stage == "release/evidence"
        release_id = payload["release_id"]
        root = self.work_dir / "release-evidence" / release_id
        evidence = {
            **payload["domains"]["analytical_query"],
            "schema_version": "1.0",
            "access_class": "PUBLIC",
            "raw_or_bronze": False,
        }
        evidence_hash = hashlib.sha256(canonical_json_dumps(evidence).encode()).hexdigest()
        evidence_id = f"p21-analytical_query-{evidence_hash[:32]}"
        artifact = root / f"{evidence_id}.json"
        _json(artifact, evidence)
        domains = {name: {"status": "disabled"} for name in TOOL.ACTIVATION_DOMAINS}
        domains["analytical_query"] = {
            "status": "promoted",
            "evidence": [
                {
                    "evidence_id": evidence_id,
                    "kind": "approved_view_registry",
                    "path": str(artifact.resolve()),
                    "sha256": _hash(artifact),
                }
            ],
        }
        manifest = root / "activation-manifest.json"
        _json(
            manifest,
            {"schema_version": "1.0", "release_id": release_id, "domains": domains},
        )
        return {
            "status": "promoted",
            "release_id": release_id,
            "manifest_path": str(manifest.resolve()),
            "manifest_sha256": _hash(manifest),
            "artifacts": [
                {
                    "domain": "analytical_query",
                    "evidence_id": evidence_id,
                    "sha256": _hash(artifact),
                }
            ],
        }


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, Any]:
    state_dir = tmp_path / "state"
    work_dir = tmp_path / "work"
    state_dir.mkdir()
    work_dir.mkdir()
    runtime_contracts = runtime_table_contracts()
    contracts = {
        str(contract.table_name): contract
        for contract in runtime_contracts.values()
        if str(contract.table_name) in TOOL.GOLD_TABLES and contract.zone == "gold"
    }
    committed = datetime(2026, 9, 7, tzinfo=UTC)
    counts = {
        "gold.entity_current": 2,
        "gold.entity_relationship": 1,
        "gold.quality_profiles": 1,
        "gold.company_counterparty_entity_profiles": 1,
        "gold.company_counterparty_entity_relationships": 1,
        "gold.company_counterparty_match_candidates": 1,
        "gold.company_counterparty_financial_observations": 1,
        "gold.company_counterparty_procurement_observations": 0,
        "gold.company_counterparty_review_signals": 1,
        "gold.company_counterparty_composite_lineage": 1,
    }
    snapshots = {
        table_name: LakeSnapshotRef(
            table_name=table_name,
            snapshot_id=f"snapshot-{index}",
            schema_hash=HashRef(hex_digest=f"{index + 1:064x}"),
            row_count=counts[table_name],
            committed_at=committed,
        )
        for index, table_name in enumerate(TOOL.GOLD_TABLES)
    }
    reader = FakeReader(contracts, snapshots)
    factory = FakeReaderFactory(reader)
    service = FakePromotionService(work_dir)

    context_tar = tmp_path / "release-context.tar"
    context_tar.write_bytes(b"exact immutable Docker build context")
    context_hash = _hash(context_tar)
    new_release = f"sha-{context_hash[:40]}"
    identity = tmp_path / "release-identity.json"
    _json(
        identity,
        {
            "schema_version": "1.0",
            "kind": "content_snapshot",
            "release_id": new_release,
            "source": {
                "context_tar_path": str(context_tar.resolve()),
                "context_tar_sha256": context_hash,
            },
            "images": {
                "api": {
                    "reference": f"ghcr.io/example/cpdi/api:{new_release}",
                    "content_sha256": "sha256:" + "a" * 64,
                    "source_context_tar_sha256": context_hash,
                },
                "dagster": {
                    "reference": f"ghcr.io/example/cpdi/dagster:{new_release}",
                    "content_sha256": "sha256:" + "b" * 64,
                    "source_context_tar_sha256": context_hash,
                },
            },
        },
    )

    old_root = work_dir / "release-evidence" / OLD_RELEASE
    old_root.mkdir(parents=True)
    views = [item.model_dump(mode="json") for item in P15_APPROVED_VIEWS]
    analytical = old_root / "old-analytical.json"
    _json(
        analytical,
        {
            "schema_version": "1.0",
            "kind": "approved_view_registry",
            "access_class": "PUBLIC",
            "raw_or_bronze": False,
            "views": views,
            "approved_view_registry_hash": hashlib.sha256(
                canonical_json_dumps(views).encode()
            ).hexdigest(),
            "source_revision_ids": REVISIONS,
            "quality_statuses": ["pass"],
            "source_snapshots": [
                snapshots[name].model_dump(mode="json") for name in TOOL.QUALITY_TABLES
            ],
            "materialization_id": MATERIALIZATION_ID,
        },
    )
    dane_payload = json.loads(DANE_EVIDENCE.read_text(encoding="utf-8"))
    dane_payload["provider_artifact_path"] = str(PROFILE.resolve())
    dane = old_root / "old-dane.json"
    _json(dane, dane_payload)
    domains = {name: {"status": "disabled"} for name in TOOL.ACTIVATION_DOMAINS}
    domains["analytical_query"] = {
        "status": "promoted",
        "evidence": [
            {
                "evidence_id": "old-analytical",
                "kind": "approved_view_registry",
                "path": str(analytical.resolve()),
                "sha256": _hash(analytical),
            }
        ],
    }
    domains["geography_profiles"] = {
        "status": "promoted",
        "evidence": [
            {
                "evidence_id": "old-dane",
                "kind": "geography_profile_provider",
                "path": str(dane.resolve()),
                "sha256": _hash(dane),
            }
        ],
    }
    old_manifest = old_root / "activation-manifest-with-dane.json"
    _json(
        old_manifest,
        {"schema_version": "1.0", "release_id": OLD_RELEASE, "domains": domains},
    )
    state = TOOL.PromotionState(
        release_id=new_release,
        state_dir=state_dir,
        work_dir=work_dir,
        reader_factory=factory,
        lake_contracts=runtime_contracts,
        promotion_service=service,
        clock=lambda: datetime(2026, 9, 7, 12, tzinfo=UTC),
    )
    return {
        "state": state,
        "service": service,
        "old_manifest": old_manifest,
        "analytical": analytical,
        "dane": dane,
        "identity": identity,
        "new_release": new_release,
        "snapshots": snapshots,
    }


def _promote(environment: dict[str, Any]) -> dict[str, Any]:
    return TOOL.promote_existing_evidence(
        old_manifest=environment["old_manifest"],
        old_release=OLD_RELEASE,
        new_release=environment["new_release"],
        release_identity=environment["identity"],
        state=environment["state"],
        dane_profile=PROFILE,
        geography_reference=GEOGRAPHY,
    )


def test_promotes_with_fresh_reads_and_preserves_old_artifacts(
    environment: dict[str, Any],
) -> None:
    old_bytes = {
        path: path.read_bytes()
        for path in (
            environment["old_manifest"],
            environment["analytical"],
            environment["dane"],
        )
    }

    result = _promote(environment)

    assert result["status"] == "promoted"
    assert result["source_fetch_performed"] is False
    assert result["source_job_required"] is False
    assert result["approved_query_count"] == 5
    assert environment["service"].calls[0][0] == "release/evidence"
    assert all(path.read_bytes() == content for path, content in old_bytes.items())
    manifest = Path(result["manifest_path"])
    assert manifest.parent.name == environment["new_release"]
    config = ActivationConfig.from_path(manifest)
    assert {
        name for name, domain in config.domains.items() if domain.promoted
    } == TOOL.PROMOTED_DOMAINS
    analytical = config.domains["analytical_query"].evidence[0]
    assert analytical.path not in old_bytes
    acceptance = analytical.payload["existing_evidence_promotion"]
    assert acceptance["status"] == "pass"
    assert acceptance["source_fetch_performed"] is False
    assert acceptance["approved_queries"]["query_count"] == 5
    assert acceptance["gold"]["semantics"]["auto_usable"] is False


@pytest.mark.parametrize(
    "failure",
    ["runtime_release", "identity_hash", "image_context", "manifest_schema"],
)
def test_rejects_wrong_release_hash_or_schema_before_writing(
    environment: dict[str, Any], failure: str
) -> None:
    if failure == "runtime_release":
        environment["state"] = TOOL.PromotionState(
            release_id="sha-" + "f" * 40,
            state_dir=environment["state"].state_dir,
            work_dir=environment["state"].work_dir,
            reader_factory=environment["state"].reader_factory,
            lake_contracts=environment["state"].lake_contracts,
            promotion_service=environment["state"].promotion_service,
        )
    elif failure == "identity_hash":
        identity = json.loads(environment["identity"].read_text(encoding="utf-8"))
        identity["source"]["context_tar_sha256"] = "0" * 64
        _json(environment["identity"], identity)
    elif failure == "image_context":
        identity = json.loads(environment["identity"].read_text(encoding="utf-8"))
        identity["images"]["api"]["source_context_tar_sha256"] = "0" * 64
        _json(environment["identity"], identity)
    else:
        manifest = json.loads(environment["old_manifest"].read_text(encoding="utf-8"))
        manifest["schema_version"] = "2.0"
        _json(environment["old_manifest"], manifest)

    with pytest.raises(ContractViolation):
        _promote(environment)

    assert not (
        environment["state"].work_dir / "release-evidence" / environment["new_release"]
    ).exists()
    assert not environment["service"].calls


def test_rejects_tampered_old_domain_hash_before_writing(environment: dict[str, Any]) -> None:
    environment["analytical"].write_text("{}", encoding="utf-8")

    with pytest.raises(ContractViolation) as error:
        _promote(environment)

    assert error.value.to_error_detail().code == "API_ACTIVATION_EVIDENCE_HASH_MISMATCH"
    assert not environment["service"].calls


def test_partial_snapshot_set_requires_a_new_bounded_job(environment: dict[str, Any]) -> None:
    analytical = json.loads(environment["analytical"].read_text(encoding="utf-8"))
    analytical["source_snapshots"].pop()
    _json(environment["analytical"], analytical)
    manifest = json.loads(environment["old_manifest"].read_text(encoding="utf-8"))
    manifest["domains"]["analytical_query"]["evidence"][0]["sha256"] = _hash(
        environment["analytical"]
    )
    _json(environment["old_manifest"], manifest)

    with pytest.raises(TOOL.NewSourceJobRequired) as error:
        _promote(environment)

    assert error.value.to_error_detail().code == "PROMOTION_SOURCE_SNAPSHOT_SET_INCOMPLETE"
    assert not environment["service"].calls
    assert not (
        environment["state"].work_dir / "release-evidence" / environment["new_release"]
    ).exists()


def _assert_rejected_without_mutation(environment: dict[str, Any], code: str) -> None:
    old_bytes = {
        environment[key]: environment[key].read_bytes()
        for key in ("old_manifest", "analytical", "dane", "identity")
    }
    reader = environment["state"].reader_factory.reader
    rows_before = canonical_json_dumps(reader.scoped_rows)
    snapshots_before = {
        name: snapshot.model_dump(mode="json") for name, snapshot in reader.snapshots.items()
    }
    with pytest.raises(ContractViolation) as error:
        _promote(environment)
    assert error.value.to_error_detail().code == code
    assert not environment["service"].calls
    assert not (
        environment["state"].work_dir / "release-evidence" / environment["new_release"]
    ).exists()
    assert all(path.read_bytes() == content for path, content in old_bytes.items())
    assert canonical_json_dumps(reader.scoped_rows) == rows_before
    assert {
        name: snapshot.model_dump(mode="json") for name, snapshot in reader.snapshots.items()
    } == snapshots_before


def test_rejects_missing_scoped_lineage_even_when_global_table_is_nonempty(environment):
    reader = environment["state"].reader_factory.reader
    table = "gold.company_counterparty_composite_lineage"
    assert reader.snapshots[table].row_count > 0
    reader.scoped_rows[table] = []
    _assert_rejected_without_mutation(environment, "PROMOTION_SEMANTIC_LINEAGE_MISSING")


@pytest.mark.parametrize("allowed", [True, False])
def test_only_exact_tracked_dane_evidence_may_live_outside_release(
    environment, tmp_path, monkeypatch, allowed
):
    bundle = tmp_path / "app" / "dane-market-profile-evidence.json"
    bundle.parent.mkdir()
    content = environment["dane"].read_bytes()
    bundle.write_bytes(content)
    manifest = json.loads(environment["old_manifest"].read_text())
    manifest["domains"]["geography_profiles"]["evidence"][0]["path"] = str(bundle)
    _json(environment["old_manifest"], manifest)
    monkeypatch.setattr(
        TOOL, "BUNDLED_DANE_EVIDENCE", bundle if allowed else bundle.with_name("different.json")
    )
    if allowed:
        assert _promote(environment)["status"] == "promoted"
        assert bundle.read_bytes() == content
    else:
        _assert_rejected_without_mutation(environment, "PROMOTION_OLD_ARTIFACT_PATH_INVALID")


def test_rejects_partial_scoped_lineage_read(environment, monkeypatch):
    reader = environment["state"].reader_factory.reader
    execute = reader.execute_arrow_bounded

    def partial(sql, *args, **kwargs):
        if sql.startswith("SELECT source_revision_ids FROM gold.company_counterparty_composite"):
            assert tuple(args[0]) == (MATERIALIZATION_ID,)
            return _table(["source_revision_ids"], [])
        return execute(sql, *args, **kwargs)

    monkeypatch.setattr(reader, "execute_arrow_bounded", partial)
    _assert_rejected_without_mutation(environment, "PROMOTION_SEMANTIC_READ_PARTIAL")


@pytest.mark.parametrize("table", TOOL.GOLD_TABLES)
def test_rejects_actual_type_drift_despite_unchanged_snapshot_metadata(environment, table):
    reader = environment["state"].reader_factory.reader
    original = reader.schemas[table]
    reader.schemas[table] = original.set(0, pa.field(original.field(0).name, pa.int64()))
    _assert_rejected_without_mutation(environment, "PROMOTION_GOLD_SCHEMA_MISMATCH")


@pytest.mark.parametrize("table", TOOL.GOLD_TABLES)
def test_rejects_actual_required_field_nulls_even_with_not_null_metadata(environment, table):
    reader = environment["state"].reader_factory.reader
    column = next(column for column in reader.contracts[table].columns if not column.nullable)
    reader.null_counts[table] = {column.name: 1}
    _assert_rejected_without_mutation(environment, "PROMOTION_GOLD_NULLABILITY_MISMATCH")


@pytest.mark.parametrize("drift", ["missing", "extra", "type", "unknown_nullability"])
def test_rejects_physical_schema_drift_despite_matching_arrow_schema(environment, drift):
    reader = environment["state"].reader_factory.reader
    rows = reader.physical_schemas["gold.entity_current"]
    code = "PROMOTION_GOLD_SCHEMA_MISMATCH"
    if drift == "missing":
        rows.pop()
    elif drift == "extra":
        rows.append({"column_name": "unexpected", "data_type": "VARCHAR", "is_nullable": "YES"})
    elif drift == "type":
        rows[0]["data_type"] = "BIGINT"
    else:
        rows[0]["is_nullable"] = "unknown"
        code = "PROMOTION_GOLD_NULLABILITY_MISMATCH"
    _assert_rejected_without_mutation(environment, code)


@pytest.mark.parametrize("drift", ["list_element", "timestamp_unit", "unknown_contract_type"])
def test_rejects_nested_or_temporal_type_drift_and_unknown_contract(environment, drift):
    reader = environment["state"].reader_factory.reader
    table = "gold.entity_current"
    schema = reader.schemas[table]
    if drift == "unknown_contract_type":
        contract = reader.contracts[table]
        changed = contract.columns[0].model_copy(update={"logical_type": "unknown"})
        replacement = contract.model_copy(update={"columns": [changed, *contract.columns[1:]]})
        contracts = environment["state"].lake_contracts
        key = next(key for key, value in contracts.items() if value.table_name == table)
        contracts[key] = replacement
        code = "PROMOTION_GOLD_CONTRACT_TYPE_UNSUPPORTED"
    else:
        name, data_type = (
            ("source_revision_ids", pa.list_(pa.int64()))
            if drift == "list_element"
            else ("updated_at", pa.timestamp("ms", tz="UTC"))
        )
        reader.schemas[table] = schema.set(schema.get_field_index(name), pa.field(name, data_type))
        code = "PROMOTION_GOLD_SCHEMA_MISMATCH"
    _assert_rejected_without_mutation(environment, code)


def test_operator_has_no_cluster_fetch_backup_or_sso_surface() -> None:
    source = TOOL_PATH.read_text(encoding="utf-8").casefold()
    assert "kubectl" not in source
    assert "urlopen" not in source
    assert "requests." not in source
    assert "subprocess" not in source
    assert "backup" not in source
    assert "sso" not in source
    assert "git commit" not in source
