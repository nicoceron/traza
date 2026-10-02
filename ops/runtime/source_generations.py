"""The single code-bound directory lifecycle. No source URLs or paths from requests."""

import hashlib
import sqlite3
from pathlib import Path

from cpdi_catalog_state import SourceGenerationFiles, company_directory as reader
from cpdi_contracts import Conflict, ContractViolation, NotFound, canonical_json_hash
from cpdi_contracts.source_generations import (
    GenerationContract,
    GenerationPreview,
    GenerationPromotionResult,
    promotion_request_hash,
)
from cpdi_source_socrata import company_directory as adapter


def directory_meaning_contract():
    """Reviewed declaration of the existing adapter, not a steward's approval."""
    return {
        "mapping_id": adapter.VERSION,
        "source_identity": adapter.SOURCE_ID,
        "status": "executable_candidate_projection_not_identity_resolution",
        "grain": "One observed corporate NIT base and source name per publication year.",
        "statistical_scope": "Supersociedades publication only; not all companies.",
        "fields": [
            {
                "source": "nit",
                "target": "nit_base",
                "unit": "identifier",
                "rule": "No source check digit; calculated digits are separate.",
            },
            {"source": "raz_n_social", "target": "name", "unit": "source text"},
            {
                "source": "a_o_de_corte",
                "target": "source_year",
                "unit": "year",
                "rule": "Publication coverage, not current registry status.",
            },
        ],
        "time_basis": ["a_o_de_corte is publication coverage, not current registry status."],
        "join_scope": "No canonical identity merge; candidate identity retains source and name.",
        "scope": "Only corporate-range nine-digit NIT bases accepted by the fixed adapter.",
        "documentation": [adapter.METADATA_URL],
        "warnings": [
            "No financial metrics, legal registration, identity or risk clearance is asserted.",
            "CC_40_BY_SA metadata is a technical reuse gate, not legal clearance.",
        ],
        "source_schema": adapter.SCHEMA,
        "license_id": "CC_40_BY_SA",
    }


def directory_generation_contract(raw=None):
    raw = directory_meaning_contract() if raw is None else raw
    return GenerationContract(
        projection=adapter.VERSION,
        source_id=adapter.SOURCE_ID,
        reader_sha256=hashlib.sha256(Path(reader.__file__).read_bytes()).hexdigest(),
        adapter_sha256=hashlib.sha256(Path(adapter.__file__).read_bytes()).hexdigest(),
        meaning_contract_sha256=canonical_json_hash(raw),
        rights_sha256=canonical_json_hash(
            {"source_id": adapter.SOURCE_ID, "license_id": "CC_40_BY_SA"}
        ),
    )


class SourceGenerationService:
    def __init__(self, application, catalog, root, index, clock):
        self.application, self.catalog, self.index, self.clock = application, catalog, index, clock
        self.root = Path(root)
        self.files = SourceGenerationFiles(self.root / "generations")

    def contract(self):
        raw = self.index.raw_contract(adapter.VERSION)
        if raw != directory_meaning_contract():
            raise ContractViolation(
                "Directory meaning contract is not the current code binding.",
                code="SOURCE_GENERATION_CONTRACT_CHANGED",
            )
        return directory_generation_contract(raw)

    def _candidate(self, generation, contract):
        if generation.contract != contract:
            raise Conflict(
                "Candidate was validated against different reader/adapter/meaning/rights.",
                code="SOURCE_GENERATION_CONTRACT_CHANGED",
            )
        path = self.files.verify(generation)

        def validate_observation(value):
            rebuilt = adapter.project_page(
                [
                    {
                        "source_row_id": value["source_row_id"],
                        "nit": value["nit_literal"],
                        "raz_n_social": value["name"],
                        "a_o_de_corte": str(value["source_year"]),
                    }
                ],
                revision_id=value["revision_id"],
                page_sha256=value["page_sha256"],
            )["observations"]
            if rebuilt != [value]:
                raise ContractViolation(
                    "Candidate adapter output differs.", code="SOURCE_GENERATION_ADAPTER_INVALID"
                )

        manifest = self.files.inspect(path, validate_observation=validate_observation)
        if (
            canonical_json_hash(manifest) != generation.manifest_sha256
            or manifest["revision_id"] != generation.source_revision
        ):
            raise ContractViolation(
                "Candidate manifest differs.", code="SOURCE_GENERATION_FILE_INVALID"
            )
        if manifest["source_revision"].get("fields") != adapter.SCHEMA:
            raise ContractViolation(
                "Candidate source schema differs.", code="SOURCE_GENERATION_SCHEMA_CHANGED"
            )
        self.files.verify(generation)
        return path

    def page(self, context, *, before=None, limit=20):
        with self.application.read(context) as app:
            app.source_generation_audit.authorize(context)
            with self.catalog.read(context) as catalog:
                return catalog.source_generations.page(before=before, limit=limit)

    def stage_retained(self, context):
        """Explicit initial adoption candidate; copying never changes serving/head."""
        with self.application.read(context) as app:
            app.source_generation_audit.authorize(context)
            with self.catalog.read(context) as catalog:
                replay = catalog.source_generations.stage_operation(context)
                if replay is not None:
                    return replay
        contract = self.contract()
        generation = self.files.stage(
            self.root / "directory.sqlite",
            contract,
            clock=self.clock,
            staged_by=str(context.principal_id),
        )
        self._candidate(generation, contract)
        # Recheck permission after file I/O, before recording the candidate.
        with self.application.write(context) as app:
            app.source_generation_audit.authorize(context)
            if self.contract() != contract:
                raise Conflict("Contract changed.", code="SOURCE_GENERATION_CONTRACT_CHANGED")
            with self.catalog.write(context) as catalog:
                return catalog.source_generations.stage(generation, context)

    def preview(self, generation_id, action, context):
        if action not in {"promote", "rollback"}:
            raise ContractViolation("Unknown promotion action.", code="SOURCE_ACTION_INVALID")
        with self.application.read(context) as app:
            app.source_generation_audit.authorize(context)
        with self.catalog.read(context) as catalog:
            generation = catalog.source_generations.get(generation_id)
        contract = self.contract()
        self._candidate(generation, contract)
        with self.application.read(context) as app:
            authority = app.source_generation_audit.authority(
                context, contract.meaning_contract_sha256
            )
            if self.contract() != contract:
                raise Conflict("Contract changed.", code="SOURCE_GENERATION_CONTRACT_CHANGED")
            with self.catalog.read(context) as catalog:
                head = catalog.source_generations.head()
                if generation_id == head.current_generation_id or (
                    action == "rollback" and generation_id != head.previous_generation_id
                ):
                    raise Conflict(
                        "Generation action is stale.", code="SOURCE_GENERATION_VERSION_CONFLICT"
                    )
            raw = dict(
                schema_version="source-promotion-preview/1",
                generation=generation.model_dump(mode="json"),
                head=head.model_dump(mode="json"),
                action=action,
                authority_sha256=authority,
            )
            return GenerationPreview.model_validate({**raw, "sha256": canonical_json_hash(raw)})

    def _project(self, receipt, context):
        try:
            with self.application.write(context) as app:
                app.source_generation_audit.project(receipt, context)
        except (sqlite3.Error, OSError):
            # The catalog committed already. This is honest partial completion,
            # not permission to repromote. Same-key reconciliation repairs P05.
            with self.application.read(context) as app:
                app.source_generation_audit.authorize(context)
            return GenerationPromotionResult(
                receipt=receipt, audit_projection="pending_reconciliation"
            )
        return GenerationPromotionResult(receipt=receipt, audit_projection="recorded")

    def operation(self, key, request_sha256, context):
        with self.application.read(context) as app:
            app.source_generation_audit.authorize(context)
            with self.catalog.read(context) as catalog:
                receipt = catalog.source_generations.operation(key, request_sha256, context)
        if receipt is None:
            raise NotFound("Promotion not committed.", code="SOURCE_PROMOTION_NOT_FOUND")
        return receipt

    def reconcile(self, key, request_sha256, context):
        return self._project(self.operation(key, request_sha256, context), context)

    def promote(self, command, context):
        digest = promotion_request_hash(adapter.VERSION, command)
        # P05 BEGIN IMMEDIATE fences revocation/meaning changes across the P04
        # decision window. P04 is the authority; the two stores are NOT atomic.
        with self.application.write(context) as app:
            app.source_generation_audit.authorize(context)
            with self.catalog.read(context) as catalog:
                receipt = catalog.source_generations.operation(
                    context.idempotency_key, digest, context
                )
                generation = (
                    None if receipt else catalog.source_generations.get(command.generation_id)
                )
            if receipt is None:
                contract = self.contract()
                self._candidate(generation, contract)
                authority = app.source_generation_audit.authority(
                    context, contract.meaning_contract_sha256
                )
                if self.contract() != contract:
                    raise Conflict("Contract changed.", code="SOURCE_GENERATION_CONTRACT_CHANGED")
                with self.catalog.write(context) as catalog:
                    receipt = catalog.source_generations.promote(command, authority, context)
        return self._project(receipt, context)
