"""Fresh contract proofs using the existing buyer acquisition/state owner."""

from __future__ import annotations

import asyncio
import hashlib
import re
import tempfile
import uuid
from pathlib import Path

from cpdi_contracts import (
    ContractViolation,
    DependencyUnavailable,
    IntegrityFailure,
    NotFound,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    ResourceLimitExceeded,
    canonical_json_dumps,
    canonical_json_hash,
)
from cpdi_contracts.renewal_reviews import ContractIdentity, ContractRevalidation
from cpdi_source_socrata import buyer_schema_for_stage, contract_query, normalize_contract
from ops.runtime.opportunity_reads import BUCKET, FILL_SECONDS, MAX_BYTES, _json, safe_cause


class ContractRevalidationReads:
    def __init__(self, owner):
        self.owner = owner
        self.store = owner.store

    def _put(self, work, name, value, key):
        data = canonical_json_dumps(value).encode()
        if len(data) > MAX_BYTES:
            raise ResourceLimitExceeded("Proof too large.", code="BUYER_SNAPSHOT_TOO_LARGE")
        path = work / name
        path.write_bytes(data)
        return self.store.put_file(
            path, ObjectKey(key(data)), ObjectMetadata(content_type="application/json")
        )

    def _retain(self, proof, payloads, responses, projection_path, work):
        raw = projection_path.read_bytes()
        if len(raw) > MAX_BYTES or hashlib.sha256(raw).hexdigest() != responses[1]["body_sha256"]:
            raise IntegrityFailure("Source changed.", code="BUYER_FETCH_INTEGRITY")
        replay = normalize_contract(proof.identity, _json(raw), payloads[0], payloads[2], responses)
        if replay != proof:
            raise IntegrityFailure("Proof changed.", code="BUYER_FETCH_INTEGRITY")
        projection = self.store.put_file(
            projection_path,
            ObjectKey(f"projections/{hashlib.sha256(raw).hexdigest()}.json"),
            ObjectMetadata(content_type="application/json"),
        )
        retained = self._put(
            work, "contract.json", proof, lambda _data: f"contract-proofs/{proof.proof_id}.json"
        )

        # Full metadata may contain contacts: retain only the approved license, schema
        # and exported revision. Exact original metadata response hashes stay in proof.
        def selected_metadata(payload):
            return {
                "id": proof.dataset_id,
                "licenseId": payload["licenseId"],
                "rowsUpdatedAt": proof.source_revision,
                "columns": [
                    {"fieldName": field, "dataTypeName": kind}
                    for field, kind in buyer_schema_for_stage("contracts").items()
                ],
            }

        bundle = {
            "version": "contract-provenance/2",
            "proof_ref": retained.model_dump(mode="json"),
            "projection_ref": projection.model_dump(mode="json"),
            "query": contract_query(proof.identity),
            "metadata_before": selected_metadata(payloads[0]),
            "metadata_after": selected_metadata(payloads[2]),
            "metadata_bodies_retained": False,
        }
        provenance = self._put(
            work,
            "provenance.json",
            bundle,
            lambda data: (
                f"contract-provenance/{proof.proof_id}/{hashlib.sha256(data).hexdigest()}.json"
            ),
        )
        self._verify(proof, retained)
        return (
            retained,
            [retained, projection, provenance],
            sum(item.size_bytes for item in (retained, projection, provenance)),
        )

    def _verify(self, proof, proof_ref):
        prefix = f"contract-provenance/{proof.proof_id}/"
        objects = list(self.store.list_prefix(prefix, limit=2))
        if (
            len(objects) != 1
            or objects[0].key.root != f"{prefix}{objects[0].sha256.hex_digest}.json"
        ):
            raise ValueError("provenance binding")
        stat = objects[0]
        ref = ObjectRef(
            bucket=BUCKET,
            key=stat.key,
            sha256=stat.sha256,
            size_bytes=stat.size_bytes,
            content_type="application/json",
        )
        bundle = _json(self.owner._object_bytes(ref))
        if (
            set(bundle)
            != {
                "version",
                "proof_ref",
                "projection_ref",
                "query",
                "metadata_before",
                "metadata_after",
                "metadata_bodies_retained",
            }
            or bundle["version"] not in {"contract-provenance/1", "contract-provenance/2"}
            or bundle["proof_ref"] != proof_ref.model_dump(mode="json")
            or bundle["query"] != [list(pair) for pair in contract_query(proof.identity)]
            or bundle["metadata_bodies_retained"] is not False
        ):
            raise ValueError("provenance identity")
        if bundle["version"] == "contract-provenance/1" and (
            not isinstance(bundle["metadata_before"], dict)
            or not isinstance(bundle["metadata_after"], dict)
            or "licenseId" not in bundle["metadata_before"]
            or "licenseId" not in bundle["metadata_after"]
        ):
            # Legacy v1 provenance predates licenseId retention; never invent
            # missing license metadata—require explicit revalidation instead.
            raise IntegrityFailure(
                "Legacy contract proof requires revalidation under current license rules.",
                code="BUYER_CONTRACT_PROOF_LEGACY_UNLICENSED",
            )
        projection = ObjectRef.model_validate(bundle["projection_ref"])
        response = proof.responses[1]
        if (
            projection.key.root != f"projections/{response.body_sha256}.json"
            or projection.sha256.hex_digest != response.body_sha256
            or projection.size_bytes != response.size_bytes
        ):
            raise ValueError("source response binding")
        replay = normalize_contract(
            proof.identity,
            _json(self.owner._object_bytes(projection)),
            bundle["metadata_before"],
            bundle["metadata_after"],
            [item.model_dump(mode="json") for item in proof.responses],
        )
        if replay != proof:
            raise ValueError("source replay")

    def resolve(self, proof_id):
        if not isinstance(proof_id, str) or not re.fullmatch(r"cr-[a-f0-9]{64}", proof_id):
            raise ContractViolation("Invalid contract proof.", code="BUYER_CONTRACT_PROOF_INVALID")
        try:
            stat = self.store.stat(ObjectKey(f"contract-proofs/{proof_id}.json"))
        except NotFound:
            if getattr(self.owner, "remote_store", None) is not None:
                hydrated = self.owner.remote_store.hydrate_by_id(
                    "contract", proof_id, self.store, scratch_dir=self.owner.scratch
                )
                if hydrated is not None:
                    try:
                        stat = self.store.stat(ObjectKey(f"contract-proofs/{proof_id}.json"))
                    except NotFound:
                        stat = None
                else:
                    stat = None
            else:
                stat = None
            if stat is None:
                raise NotFound(
                    "Contract proof is unavailable.", code="BUYER_CONTRACT_PROOF_NOT_FOUND"
                ) from None

        def _load_and_verify(target_stat):
            ref = ObjectRef(
                bucket=BUCKET,
                key=target_stat.key,
                sha256=target_stat.sha256,
                size_bytes=target_stat.size_bytes,
                content_type="application/json",
            )
            proof = ContractRevalidation.model_validate_json(self.owner._object_bytes(ref))
            if proof.proof_id != proof_id:
                raise ValueError("proof identity")
            self._verify(proof, ref)
            return proof.model_dump(mode="json")

        try:
            return _load_and_verify(stat)
        except IntegrityFailure as exc:
            if exc.to_error_detail().code == "BUYER_CONTRACT_PROOF_LEGACY_UNLICENSED":
                raise
            remote = getattr(self.owner, "remote_store", None)
            if remote is not None:
                hydrated = remote.hydrate_by_id(
                    "contract", proof_id, self.store, scratch_dir=self.owner.scratch
                )
                if hydrated is not None:
                    try:
                        return _load_and_verify(
                            self.store.stat(ObjectKey(f"contract-proofs/{proof_id}.json"))
                        )
                    except IntegrityFailure as retry_exc:
                        if (
                            retry_exc.to_error_detail().code
                            == "BUYER_CONTRACT_PROOF_LEGACY_UNLICENSED"
                        ):
                            raise
                    except (ContractViolation, ValueError, TypeError, KeyError, OSError):
                        pass
            raise IntegrityFailure(
                "Contract proof failed verification.", code="BUYER_CONTRACT_PROOF_INTEGRITY"
            ) from None
        except (ContractViolation, ValueError, TypeError, KeyError, OSError):
            remote = getattr(self.owner, "remote_store", None)
            if remote is not None:
                hydrated = remote.hydrate_by_id(
                    "contract", proof_id, self.store, scratch_dir=self.owner.scratch
                )
                if hydrated is not None:
                    try:
                        return _load_and_verify(
                            self.store.stat(ObjectKey(f"contract-proofs/{proof_id}.json"))
                        )
                    except IntegrityFailure as retry_exc:
                        if (
                            retry_exc.to_error_detail().code
                            == "BUYER_CONTRACT_PROOF_LEGACY_UNLICENSED"
                        ):
                            raise
                    except (ContractViolation, ValueError, TypeError, KeyError, OSError):
                        pass
            raise IntegrityFailure(
                "Contract proof failed verification.", code="BUYER_CONTRACT_PROOF_INTEGRITY"
            ) from None

    async def read(self, identity):
        identity = ContractIdentity.model_validate(
            identity.model_dump(mode="json") if isinstance(identity, ContractIdentity) else identity
        )
        try:
            async with asyncio.timeout(FILL_SECONDS):
                async with self.owner._fill_lock():
                    self.owner._cleanup()
                    run_id = f"buyer-contract-{uuid.uuid4().hex}"
                    # No lookup path: every explicit revalidation spends one normal
                    # shared acquisition admission. A read retry is never called reuse.
                    key = canonical_json_hash(
                        {
                            "version": "contract-revalidation/1",
                            "contract": identity.model_dump(mode="json"),
                            "query": contract_query(identity),
                        }
                    )
                    self.owner._reserve(key, run_id)
                    try:
                        with tempfile.TemporaryDirectory(
                            prefix="run-", dir=self.owner.scratch
                        ) as temporary:
                            work = Path(temporary)
                            (
                                payloads,
                                responses,
                                projection_path,
                                acquired,
                            ) = await self.owner._acquire(
                                "contracts", contract_query(identity), run_id, work
                            )
                            proof = normalize_contract(
                                identity, payloads[1], payloads[0], payloads[2], responses
                            )
                            reference, retained_refs, retained = self._retain(
                                proof, payloads, responses, projection_path, work
                            )
                            verified = self.resolve(proof.proof_id)
                        cached_at = self.owner.now()
                        self.owner.cache.commit(key, run_id, cached_at, reference)
                        self.owner.cache.account(run_id, acquired + retained)
                        if getattr(self.owner, "remote_store", None) is not None:
                            await asyncio.to_thread(
                                self.owner.remote_store.publish_bundle,
                                "contract",
                                local_store=self.store,
                                root_ref=reference,
                                refs=retained_refs,
                                cache_key=None,
                                id_key=proof.proof_id,
                                cached_at=cached_at,
                                observed_at=verified.get("observed_at"),
                            )
                        return verified
                    except BaseException as error:
                        details = safe_cause(error, "contracts")
                        self.owner.cache.fail(run_id, details["cause_code"])
                        if isinstance(
                            error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)
                        ):
                            raise
                        if isinstance(error, ContractViolation):
                            raise
                        raise DependencyUnavailable(
                            "Contract read failed.",
                            code="BUYER_SOURCE_UNAVAILABLE",
                            details=details,
                        ) from None
        except TimeoutError:
            raise DependencyUnavailable(
                "Contract read timed out.", code="BUYER_SOURCE_TIMEOUT"
            ) from None
