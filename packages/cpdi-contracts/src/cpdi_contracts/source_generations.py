"""Closed lifecycle for the existing Supersociedades directory projection.

Catalog receipts are authoritative. Application audit projection is recoverable;
no transaction spanning the two SQLite stores is implied.
"""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from cpdi_contracts import canonical_json_hash

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
GenerationId = Annotated[str, Field(pattern=r"^generation-[a-f0-9]{64}$")]
Projection = Literal["supersoc-company-directory/1"]
Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class GenerationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GenerationContract(GenerationModel):
    projection: Projection
    source_id: Literal["www.datos.gov.co:6cat-2gcs"]
    reader_sha256: Digest
    adapter_sha256: Digest
    meaning_contract_sha256: Digest
    rights_sha256: Digest


class SourceGeneration(GenerationModel):
    schema_version: Literal["source-generation/1"] = "source-generation/1"
    generation_id: GenerationId
    contract: GenerationContract
    artifact_sha256: Digest
    artifact_bytes: Annotated[int, Field(gt=0, le=100_000_000)]
    manifest_sha256: Digest
    source_revision: Digest
    observed_at: AwareDatetime
    candidate_count: Annotated[int, Field(gt=0, le=250_000)]
    retained_observations: Annotated[int, Field(gt=0, le=250_000)]
    staged_at: AwareDatetime
    staged_by: Identifier
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        content = self.model_dump(mode="json", exclude={"sha256"})
        if canonical_json_hash(content) != self.sha256:
            raise ValueError("SOURCE_GENERATION_HASH_INVALID")
        identity = self.model_dump(
            mode="json", exclude={"sha256", "generation_id", "staged_at", "staged_by"}
        )
        if self.generation_id != "generation-" + canonical_json_hash(identity):
            raise ValueError("SOURCE_GENERATION_ID_INVALID")
        return self


class GenerationHead(GenerationModel):
    projection: Projection
    version: Annotated[int, Field(ge=0)]
    current_generation_id: GenerationId | None
    previous_generation_id: GenerationId | None
    receipt_sha256: Digest | None

    @model_validator(mode="after")
    def binding(self) -> Self:
        if self.version == 0:
            if any((self.current_generation_id, self.previous_generation_id, self.receipt_sha256)):
                raise ValueError("SOURCE_GENERATION_HEAD_INVALID")
        elif (
            self.current_generation_id is None
            or self.receipt_sha256 is None
            or ((self.version == 1) != (self.previous_generation_id is None))
            or self.current_generation_id == self.previous_generation_id
        ):
            raise ValueError("SOURCE_GENERATION_HEAD_INVALID")
        return self


class GenerationPromotionCommand(GenerationModel):
    generation_id: GenerationId
    generation_sha256: Digest
    expected_version: Annotated[int, Field(ge=0)]
    expected_current_generation_id: GenerationId | None
    action: Literal["promote", "rollback"]
    preview_sha256: Digest
    reason: Annotated[str, Field(min_length=10, max_length=2000)]


class GenerationPromotionReceipt(GenerationModel):
    schema_version: Literal["source-promotion/1"] = "source-promotion/1"
    projection: Projection
    generation_id: GenerationId
    generation_sha256: Digest
    action: Literal["promote", "rollback"]
    version: Annotated[int, Field(ge=1)]
    previous_generation_id: GenerationId | None
    prior_previous_generation_id: GenerationId | None
    prior_receipt_sha256: Digest | None
    actor_id: Identifier
    tenant_id: Identifier
    operation_key_sha256: Digest
    request_sha256: Digest
    authority_sha256: Digest
    promoted_at: AwareDatetime
    reason: Annotated[str, Field(min_length=10, max_length=2000)]
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SOURCE_PROMOTION_HASH_INVALID")
        if self.version == 1:
            if (
                any(
                    (
                        self.previous_generation_id,
                        self.prior_previous_generation_id,
                        self.prior_receipt_sha256,
                    )
                )
                or self.action != "promote"
            ):
                raise ValueError("SOURCE_PROMOTION_CHAIN_INVALID")
        elif self.previous_generation_id is None or self.prior_receipt_sha256 is None:
            raise ValueError("SOURCE_PROMOTION_CHAIN_INVALID")
        if self.generation_id == self.previous_generation_id or (
            self.action == "rollback" and self.generation_id != self.prior_previous_generation_id
        ):
            raise ValueError("SOURCE_PROMOTION_CHAIN_INVALID")
        return self


def promotion_request_hash(projection: str, command: GenerationPromotionCommand) -> str:
    return canonical_json_hash(
        {"projection": projection, "command": command.model_dump(mode="json")}
    )


class GenerationPreview(GenerationModel):
    schema_version: Literal["source-promotion-preview/1"] = "source-promotion-preview/1"
    generation: SourceGeneration
    head: GenerationHead
    action: Literal["promote", "rollback"]
    authority_sha256: Digest
    sha256: Digest

    @model_validator(mode="after")
    def integrity(self) -> Self:
        if canonical_json_hash(self.model_dump(mode="json", exclude={"sha256"})) != self.sha256:
            raise ValueError("SOURCE_PROMOTION_PREVIEW_HASH_INVALID")
        return self


class SourceGenerationPage(GenerationModel):
    head: GenerationHead
    items: Annotated[list[SourceGeneration], Field(max_length=50)]
    next_before: str | None


class GenerationPromotionResult(GenerationModel):
    receipt: GenerationPromotionReceipt
    audit_projection: Literal["recorded", "pending_reconciliation"]
