"""Checkpointed, single-host queue for exact missing-field parent assignments.

Uses the existing P07 profiler; retains aggregate presence/type counts, not values.
No historical count is invented when a parent lacks a count receipt.
"""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import json
from pathlib import Path

from cpdi_contracts import canonical_json_hash, fetch_request_fingerprint
from cpdi_ingest import HostPolicyRegistry, ManagedHttpClient
from releases.native_stack_r1.source_foundation_acceptance import digest, rows
from releases.native_stack_r1.source_foundation_live import (
    LIVE_DATASET_IDS,
    RetryWaitRecorder,
    SourceFoundationLiveRunner,
    _atomic_write_json,
    _default_historical_receipt,
    _parse_count,
    _parse_metadata,
    _SafeFetchFailure,
    _sample_profile,
    _WallClock,
    socrata_host_policy,
)
from releases.native_stack_r1.source_foundation_presence import (
    build_presence_queries,
    parse_presence_aggregate,
    quote_soql_identifier,
)
from releases.native_stack_r1.source_foundation_verify import verify_component


def _targeted_profile(payload: object, key: str) -> dict:
    if isinstance(payload, list) and len(payload) > 3:
        raise ValueError("TARGETED_SAMPLE_LIMIT_EXCEEDED")
    return _sample_profile(payload, [{"field_name": key}])


class GapProfileRunner(SourceFoundationLiveRunner):
    """Add native non-null counts only for target fields missed by bounded samples."""

    def __init__(
        self,
        *,
        target_fields: dict[str, list[str]],
        recovery_contract_sha256: str | None = None,
        recover_counts: bool = True,
        **kwargs,
    ):
        super().__init__(**kwargs)
        self.target_fields = target_fields
        self.recovery_contract_sha256 = recovery_contract_sha256
        self.recover_counts = recover_counts

    def _sample_options(self, dataset_id, metadata):
        if self._state(dataset_id).get("use_target_field_projection"):
            declared = {
                field["field_name"] for field in metadata.get("schema", {}).get("fields", [])
            }
            keys = sorted(set(self.target_fields[dataset_id]) & declared)
            select = ", ".join([":id", *(quote_soql_identifier(key) for key in keys)])
            return keys, 1, select
        return super()._sample_options(dataset_id, metadata)

    async def _run_dataset(self, dataset_id: str) -> None:
        state = self._state(dataset_id)
        state["extended_profile_status"] = "running"
        self._persist_checkpoint()
        try:
            await self._run_dataset_stages(dataset_id)
            state["extended_profile_status"] = "terminal"
        except BaseException:
            state["extended_profile_status"] = "interrupted"
            raise
        finally:
            self._persist_checkpoint()

    async def _run_dataset_stages(self, dataset_id: str) -> None:
        prior = self._state(dataset_id)
        if (
            prior.get("status") == "failed"
            and self.retry_failures
            and prior.get("error", {}).get("safe_code") == "RESPONSE_TOO_LARGE"
            and prior.get("error", {}).get("stage", "").startswith("sample_")
        ):
            prior["use_target_field_projection"] = True
        if prior.get("status") == "complete":
            await self._recheck_legacy_identity(dataset_id, prior["record"])
            if prior["record"].get("identity_recheck_error"):
                return
        if (
            prior.get("status") == "complete"
            and self.retry_failures
            and self.recover_counts
            and prior.get("record", {}).get("count_error")
            and not prior["record"].get("recovered_count_observation")
        ):
            await self._recover_count(dataset_id, prior["record"])
            if (
                prior["record"].get("count_recovery_error", {}).get("safe_code")
                == "HTTP_RETRY_DEFERRED"
            ):
                return
        await super()._run_dataset(dataset_id)
        state = self._state(dataset_id)
        if state.get("status") != "complete":
            return
        record = state["record"]
        if state.get("use_target_field_projection"):
            record["sample_projection_scope"] = "assigned_fields_only_one_row_per_window"
            if "TARGET_FIELD_PROJECTION_NOT_FULL_ROW_SAMPLE" not in record["warnings"]:
                record["warnings"].append("TARGET_FIELD_PROJECTION_NOT_FULL_ROW_SAMPLE")
        if self.recovery_contract_sha256:
            record["sparse_recovery_contract_sha256"] = self.recovery_contract_sha256
        declared = {field["field_name"] for field in record["field_key_bindings"]}
        non_null = {
            field["field_name"]
            for window in record["sample_windows"]
            for field in window["field_profiles"]
            if field.get("non_null_count", 0) > 0
        }
        target = sorted(set(self.target_fields[dataset_id]) & declared - non_null)
        if not target:
            return
        if record.get("global_presence"):
            await self._profile_sparse_fields(dataset_id, record)
            return
        if any(
            not self._retry_deadline_passed({"error": error})
            for error in record.get("presence_errors", [])
        ):
            return
        if record.get("presence_errors"):
            if self.retry_failures:
                await self._profile_sparse_fields(dataset_id, record)
            return
        row_count = record["count_observation"]["row_count"]
        if (
            row_count == 0
            and record["count_observation"].get("source") == "fresh_count_before_samples"
            and all(window["sample_count"] == 0 for window in record["sample_windows"])
        ):
            record["global_presence"] = [
                {
                    "method": "entailed_by_fresh_zero_row_count",
                    "total_rows": 0,
                    "fields": [
                        {"name": key, "non_null_count": 0, "null_count": 0} for key in target
                    ],
                    "body_sha256": record["count_observation"]["body_sha256"],
                    "observed_at": next(
                        attempt["finished_at"]
                        for attempt in reversed(state["attempts"])
                        if attempt.get("status") == "succeeded"
                        and attempt.get("stage", "").startswith("count")
                        and attempt.get("body_sha256") == record["count_observation"]["body_sha256"]
                    ),
                    "derived_at": self._timestamp(),
                }
            ]
            self._persist_checkpoint()
            return
        results = state.setdefault("presence_parts", {})
        try:
            plans = build_presence_queries(dataset_id, target)
            for plan in plans:
                part = canonical_json_hash(plan.as_dict())
                if part in results:
                    continue
                request = plan.fetch_request()
                result = await self._fetch_json(
                    dataset_id=dataset_id,
                    stage="missing_field_presence",
                    request=request,
                    parser=lambda payload, response, plan=plan: parse_presence_aggregate(
                        payload, plan
                    ),
                )
                results[part] = {
                    **result.payload,
                    "method": "source_native_non_null_count",
                    "body_sha256": result.response["body_sha256"],
                    "observed_at": self._timestamp(),
                    "query_plan": plan.as_dict(),
                }
                self._persist_checkpoint()
            record["global_presence"] = [
                results[canonical_json_hash(plan.as_dict())] for plan in plans
            ]
            record.pop("presence_errors", None)
        except _SafeFetchFailure as failure:
            record["presence_errors"] = [failure.as_dict(dataset_id, "missing_field_presence")]
        except ValueError as error:
            record["presence_errors"] = [
                {
                    "dataset_id": dataset_id,
                    "stage": "missing_field_presence",
                    "safe_code": getattr(error, "code", "PRESENCE_PLAN_INVALID"),
                }
            ]
        self._persist_checkpoint()
        if (record.get("global_presence") or record.get("presence_errors")) and all(
            self._retry_deadline_passed({"error": error})
            for error in record.get("presence_errors", [])
        ):
            await self._profile_sparse_fields(dataset_id, record)

    async def _recheck_legacy_identity(self, dataset_id: str, record: dict) -> None:
        """Bind older profiles to a source response ID without inventing it."""
        if record.get("metadata_after", {}).get("response_dataset_id") == dataset_id or record.get(
            "identity_recheck"
        ):
            return
        error = record.get("identity_recheck_error")
        if error and (not self.retry_failures or not self._retry_deadline_passed({"error": error})):
            return
        request = self._request(
            dataset_id=dataset_id,
            stage="metadata_identity_recheck",
            path=f"/api/views/{dataset_id}.json",
            query=[],
            request_part="identity-recheck",
        )
        try:
            result = await self._fetch_json(
                dataset_id=dataset_id,
                stage="metadata_identity_recheck",
                request=request,
                parser=lambda payload, response: _parse_metadata(dataset_id, payload, response),
            )
            record["identity_recheck"] = result.payload
            record.pop("identity_recheck_error", None)
            if (
                result.payload["revision"]["revision_sha256"]
                != record["metadata_after"]["revision"]["revision_sha256"]
            ):
                record["metadata_revision_stable"] = False
                record["warnings"].append("METADATA_CHANGED_SINCE_ORIGINAL_PROFILE")
        except _SafeFetchFailure as failure:
            record["identity_recheck_error"] = failure.as_dict(
                dataset_id, "metadata_identity_recheck"
            )
        self._persist_checkpoint()

    async def _recover_count(self, dataset_id: str, record: dict) -> None:
        """Recover a current count without reinterpreting old start-only windows."""
        error = record.get("count_recovery_error", record["count_error"])
        if not self._retry_deadline_passed({"error": error}):
            return
        request = self._request(
            dataset_id=dataset_id,
            stage="count_recovery_after_samples",
            path=f"/resource/{dataset_id}.json",
            query=[("$select", "count(*) AS count"), ("$limit", "1")],
            request_part="count-recovery",
        )
        try:
            result = await self._fetch_json(
                dataset_id=dataset_id,
                stage="count_recovery_after_samples",
                request=request,
                parser=_parse_count,
            )
            record["recovered_count_observation"] = {
                "row_count": result.payload["row_count"],
                "body_sha256": result.response["body_sha256"],
                "request_sha256": fetch_request_fingerprint(request).hex_digest,
                "observed_at": self._timestamp(),
                "source": "fresh_count_after_original_samples",
                "used_for_original_sample_offsets": False,
            }
            record.pop("count_recovery_error", None)
        except _SafeFetchFailure as failure:
            record["count_recovery_error"] = failure.as_dict(
                dataset_id, "count_recovery_after_samples"
            )
        self._persist_checkpoint()

    async def _profile_sparse_fields(self, dataset_id: str, record: dict) -> None:
        """Probe missing values with a bounded exact-field non-null filter."""
        windows = record.setdefault("targeted_sample_windows", [])
        done = {window["source_field_key"] for window in windows}
        errors = record.setdefault("targeted_sample_errors", {})
        targets = sorted(
            {
                field["name"]
                for part in record.get("global_presence", [])
                for field in part["fields"]
                if field["non_null_count"] > 0
            }
        )
        if record.get("presence_errors"):
            observed = {
                field["field_name"]
                for window in record["sample_windows"]
                for field in window["field_profiles"]
                if field.get("non_null_count", 0) > 0
            }
            declared = {field["field_name"] for field in record["field_key_bindings"]}
            targets = sorted(
                set(targets) | (set(self.target_fields[dataset_id]) & declared - observed)
            )
        for key in targets:
            if key in done:
                continue
            error_key = canonical_json_hash(key)
            if error_key in errors and (
                not self.retry_failures
                or not self._retry_deadline_passed({"error": errors[error_key]})
            ):
                continue
            quoted = quote_soql_identifier(key)
            request = self._request(
                dataset_id=dataset_id,
                stage="targeted_non_null_sample",
                path=f"/resource/{dataset_id}.json",
                query=[
                    ("$select", quoted),
                    ("$where", f"{quoted} IS NOT NULL"),
                    ("$order", ":id ASC"),
                    ("$limit", "3"),
                ],
                request_part=canonical_json_hash(key),
            )
            try:
                result = await self._fetch_json(
                    dataset_id=dataset_id,
                    stage="targeted_non_null_sample",
                    request=request,
                    parser=lambda payload, response, key=key: _targeted_profile(payload, key),
                )
                windows.append(
                    {
                        **result.payload,
                        "source_field_key": key,
                        "limit": 3,
                        "request_sha256": fetch_request_fingerprint(request).hex_digest,
                        "body_sha256": result.response["body_sha256"],
                        "observed_at": self._timestamp(),
                        "selection": "first_non_null_rows_not_representative_distribution",
                    }
                )
                errors.pop(error_key, None)
            except _SafeFetchFailure as failure:
                errors[error_key] = {
                    **failure.as_dict(dataset_id, "targeted_non_null_sample"),
                    "source_field_key": key,
                }
                if failure.safe_code == "HTTP_RETRY_DEFERRED":
                    self._persist_checkpoint()
                    break
            self._persist_checkpoint()


def prepare(root: Path, output: Path, batch_size: int = 16) -> dict:
    if not 1 <= batch_size <= 64:
        raise ValueError("GAP_BATCH_SIZE_INVALID")
    assignment_path = output / "assignment.json"
    if assignment_path.exists():
        assignment = json.loads(assignment_path.read_text())
        expected = assignment.pop("assignment_sha256")
        if canonical_json_hash(assignment) != expected:
            raise ValueError("GAP_ASSIGNMENT_HASH_MISMATCH")
        assignment["assignment_sha256"] = expected
        return assignment
    fields_path = root / "field-ownership.jsonl.gz"
    parents: dict[str, list[dict]] = {}
    for field in rows(fields_path):
        if field.get("evidence_kind") != "declaration_only":
            continue
        identity = field["source_identity"]
        if not identity.startswith("www.datos.gov.co:"):
            raise ValueError("GAP_UNSUPPORTED_SOURCE")
        parents.setdefault(identity, []).append(
            {
                "source_field_key": field["source_field_key"],
                "field_record_sha256": canonical_json_hash(field),
            }
        )
    # High coverage first, deterministic tie breaking; freeze once for resumption.
    identities = sorted(parents, key=lambda key: (-len(parents[key]), key))
    assignment = {
        "version": "source-foundation-gap-assignment/1",
        "field_ownership_sha256": digest(fields_path),
        "root_manifest_sha256": digest(root / "manifest.json"),
        "target_field_count": sum(map(len, parents.values())),
        "target_resource_count": len(parents),
        "parents": parents,
        "batches": [
            {
                "component": f"batch-{index // batch_size:04d}",
                "dataset_ids": [
                    identity.split(":", 1)[1] for identity in identities[index : index + batch_size]
                ],
            }
            for index in range(0, len(identities), batch_size)
        ],
        "limits": {
            "global_host_concurrency": 1,
            "requests_per_second": 1,
            "max_response_bytes": 2097152,
            "rows_per_window": 20,
            "windows_per_resource": 3,
            "max_attempts": 2,
        },
    }
    assignment["assignment_sha256"] = canonical_json_hash(assignment)
    output.mkdir(parents=True, exist_ok=True)
    _atomic_write_json(assignment_path, assignment)
    return assignment


async def execute(
    root: Path,
    output: Path,
    *,
    max_batches: int | None = None,
    retry_failures: bool = False,
    only_batches: list[str] | None = None,
    recover_counts: bool = True,
) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    # Held for the entire queue, including all batch clients: no parallel host storm.
    with (output / ".queue.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assignment = prepare(root, output)
        selected_batches = assignment["batches"][:max_batches]
        completed = []
        if only_batches is not None:
            allowed = {batch["component"] for batch in assignment["batches"]}
            if (
                max_batches is not None
                or not only_batches
                or len(set(only_batches)) != len(only_batches)
                or not set(only_batches) <= allowed
            ):
                raise ValueError("GAP_BATCH_SELECTION_INVALID")
            selected_batches = [
                batch for batch in assignment["batches"] if batch["component"] in only_batches
            ]
            prior_path = output / "progress.json"
            if prior_path.exists():
                prior = json.loads(prior_path.read_text())
                if prior["assignment_sha256"] != assignment["assignment_sha256"]:
                    raise ValueError("GAP_PROGRESS_ASSIGNMENT_CHANGED")
                seen = set()
                for item in prior["completed_batches"]:
                    name = item["component"]
                    if name not in allowed or name in seen:
                        raise ValueError("GAP_PROGRESS_COMPONENT_INVALID")
                    seen.add(name)
                    if name in only_batches:
                        continue
                    if (
                        verify_component(output / name)["manifest_sha256"]
                        != item["manifest_sha256"]
                    ):
                        raise ValueError("GAP_PROGRESS_COMPONENT_CHANGED")
                    completed.append(item)
        extension = {
            "version": "source-foundation-sparse-recovery/1",
            "assignment_sha256": assignment["assignment_sha256"],
            "baseline_windows_per_resource": 3,
            "baseline_rows_per_window": 20,
            "targeted_non_null_rows_per_field": 3,
            "targeted_query_limit_per_assigned_field": 1,
            "maximum_assigned_fields": assignment["target_field_count"],
            "max_attempts_per_request": 2,
            "max_response_bytes": 2097152,
            "reason": "Native counts distinguish empty columns from sparse sample misses.",
            "targeted_samples_representative": False,
        }
        extension_path = output / "sparse-recovery-contract.json"
        if extension_path.exists():
            if json.loads(extension_path.read_text()) != extension:
                raise ValueError("GAP_RECOVERY_CONTRACT_CHANGED")
        else:
            _atomic_write_json(extension_path, extension)
        extension_hash = digest(extension_path)
        recorder = RetryWaitRecorder()
        policy = socrata_host_policy().model_copy(update={"requests_per_second": 1.0, "burst": 1})
        client = ManagedHttpClient(
            HostPolicyRegistry([policy]), output / ".scratch", clock=_WallClock(), sleep=recorder
        )
        _atomic_write_json(
            output / "progress.json",
            {
                "assignment_sha256": assignment["assignment_sha256"],
                "completed_batches": completed,
                "planned_batches": len(assignment["batches"]),
            },
        )
        try:
            for batch in selected_batches:
                recorder.events.clear()
                component = output / batch["component"]
                runner = GapProfileRunner(
                    client=client,
                    output_dir=component,
                    historical_receipt=None,
                    dataset_ids=batch["dataset_ids"],
                    retry_recorder=recorder,
                    retry_failures=retry_failures,
                    recover_counts=recover_counts,
                    recovery_contract_sha256=extension_hash,
                    target_fields={
                        key: [
                            field["source_field_key"]
                            for field in assignment["parents"][f"www.datos.gov.co:{key}"]
                        ]
                        for key in batch["dataset_ids"]
                    },
                )
                manifest = await runner.run_async()
                verified = verify_component(component)
                completed.append(
                    {
                        "component": batch["component"],
                        "manifest_sha256": verified["manifest_sha256"],
                        "coverage": manifest["coverage"],
                    }
                )
                _atomic_write_json(
                    output / "progress.json",
                    {
                        "assignment_sha256": assignment["assignment_sha256"],
                        "completed_batches": sorted(completed, key=lambda item: item["component"]),
                        "planned_batches": len(assignment["batches"]),
                    },
                )
                print(json.dumps(completed[-1]), flush=True)
                if manifest["coverage"]["remaining"] or manifest.get("host_retry_deferred"):
                    break
        finally:
            await client.close()
        return {"completed_batches": len(completed), "planned_batches": len(assignment["batches"])}


async def recheck_original_identity(root: Path, output: Path) -> dict:
    """Recheck the seven original response identities without resampling rows."""
    with (output / ".queue.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = root / "live-socrata"
        verify_component(original)
        checkpoint = json.loads((original / "checkpoint.json").read_text())
        ids = checkpoint["dataset_ids"]
        if set(ids) != set(LIVE_DATASET_IDS) or any(
            checkpoint["datasets"][key]["status"] != "complete" for key in ids
        ):
            raise ValueError("ORIGINAL_IDENTITY_RECHECK_SCOPE_INVALID")
        policy = socrata_host_policy().model_copy(update={"requests_per_second": 1.0, "burst": 1})
        recorder = RetryWaitRecorder()
        client = ManagedHttpClient(
            HostPolicyRegistry([policy]), output / ".scratch", clock=_WallClock(), sleep=recorder
        )
        try:
            result = await GapProfileRunner(
                client=client,
                output_dir=original,
                historical_receipt=_default_historical_receipt(),
                dataset_ids=ids,
                target_fields={key: [] for key in ids},
                retry_recorder=recorder,
            ).run_async()
            verify_component(original)
            return result["counts"]
        finally:
            await client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--max-batches", type=int)
    parser.add_argument("--retry-failures", action="store_true")
    parser.add_argument("--only-batches", nargs="+")
    parser.add_argument("--original-identity-only", action="store_true")
    parser.add_argument("--skip-count-recovery", action="store_true")
    args = parser.parse_args()
    if args.max_batches is not None and args.max_batches < 1:
        parser.error("--max-batches must be positive")
    if args.original_identity_only:
        if not args.live or args.only_batches or args.max_batches:
            parser.error("--original-identity-only requires --live and no batch selector")
        print(json.dumps(asyncio.run(recheck_original_identity(args.root, args.output))))
        return
    result = (
        asyncio.run(
            execute(
                args.root,
                args.output,
                max_batches=args.max_batches,
                retry_failures=args.retry_failures,
                only_batches=args.only_batches,
                recover_counts=not args.skip_count_recovery,
            )
        )
        if args.live
        else prepare(args.root, args.output)
    )
    print(json.dumps({k: v for k, v in result.items() if k not in {"parents", "batches"}}))


if __name__ == "__main__":
    main()
