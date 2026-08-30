"""Immutable Lance index build, validation, publication, and read-back."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pyarrow as pa

from cpdi_contracts import (
    Conflict,
    ContractViolation,
    DocumentChunk,
    EvidenceRef,
    HashRef,
    IntegrityFailure,
    ObjectMetadata,
    RunContext,
    SearchBuildRequest,
    SearchIndexManifest,
    canonical_json_dumps,
)
from cpdi_object_store import search_snapshot_prefix
from cpdi_search.archive import (
    ARCHIVE_NAME,
    DATASET_DIRECTORY_NAME,
    PUBLICATION_MANIFEST_NAME,
    SNAPSHOT_METADATA_NAME,
    SearchSnapshotCache,
    archive_key,
    content_addressed_prefix,
    create_deterministic_archive,
    lance_schema_hash,
    publication_manifest_key,
    validate_publication,
)
from cpdi_search.common import (
    hash_file,
    hash_json,
    hash_text,
    now_utc,
    tree_hash,
    validate_embeddings,
    validate_identifier,
    write_canonical_json,
)
from cpdi_search.lance_runtime import lance
from cpdi_search.models import (
    DocumentChunkSource,
    EmbeddingProvider,
    SearchBuildPolicy,
    SearchPublication,
    SearchSnapshotMetadata,
    metadata_document_date,
)
from cpdi_search.projection import normalize_text

TOKEN_RE = re.compile(r"\w+", re.UNICODE)
ZERO_HASH = HashRef(hex_digest="0" * 64)


def _index_uuid(index_name: str, index_version: str, column: str, index_type: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"cpdi:{index_name}:{index_version}:{column}:{index_type}"))


def _source_codes(chunk: DocumentChunk) -> list[str]:
    raw = chunk.metadata.get("source_system_codes")
    if isinstance(raw, list):
        values = [str(item) for item in raw if str(item)]
    elif isinstance(raw, str) and raw:
        values = [raw]
    else:
        singular = chunk.metadata.get("source_system_id")
        values = [] if singular is None else [str(singular)]
    return sorted(set(values))


def _evidence(chunk: DocumentChunk) -> EvidenceRef:
    identity = {
        "chunk_id": chunk.chunk_id,
        "source_revision_id": str(chunk.source_revision_id),
        "content_hash": chunk.content_hash.hex_digest,
    }
    return EvidenceRef(
        evidence_id=f"evidence_chunk_{hash_json(identity).hex_digest}",
        evidence_type="document_chunk",
        object_id=chunk.chunk_id,
        source_revision_id=chunk.source_revision_id,
        label=chunk.title or chunk.document_id,
        access_class=chunk.access_class,
    )


def _schema(dimensions: int | None) -> pa.Schema:
    fields = [
        pa.field("document_id", pa.string(), nullable=False),
        pa.field("chunk_id", pa.string(), nullable=False),
        pa.field("object_type", pa.string(), nullable=False),
        pa.field("object_id", pa.string(), nullable=False),
        pa.field("tenant_id", pa.string()),
        pa.field("title", pa.string(), nullable=False),
        pa.field("text", pa.large_string(), nullable=False),
        pa.field("search_text", pa.large_string(), nullable=False),
        pa.field("language", pa.string(), nullable=False),
        pa.field("ordinal", pa.int32(), nullable=False),
        pa.field("source_revision_id", pa.string(), nullable=False),
        pa.field("access_class", pa.string(), nullable=False),
        pa.field("content_hash", pa.string(), nullable=False),
        pa.field("metadata_json", pa.large_string(), nullable=False),
        pa.field("evidence_json", pa.large_string(), nullable=False),
        pa.field("source_system_codes", pa.list_(pa.string()), nullable=False),
        pa.field("document_date", pa.date32()),
        pa.field("snapshot_id", pa.string(), nullable=False),
    ]
    if dimensions is not None:
        fields.append(pa.field("embedding", pa.list_(pa.float32(), dimensions)))
    return pa.schema(fields)


def _record(
    chunk: DocumentChunk,
    source_snapshot_id: str,
    embedding: Sequence[float] | None,
) -> dict[str, object]:
    evidence = _evidence(chunk)
    return {
        "document_id": chunk.document_id,
        "chunk_id": chunk.chunk_id,
        "object_type": chunk.object_type,
        "object_id": chunk.object_id,
        "tenant_id": chunk.tenant_id,
        "title": chunk.title,
        "text": chunk.text,
        "search_text": f"{chunk.title}\n{chunk.text}".strip(),
        "language": chunk.language,
        "ordinal": chunk.ordinal,
        "source_revision_id": str(chunk.source_revision_id),
        "access_class": chunk.access_class,
        "content_hash": chunk.content_hash.hex_digest,
        "metadata_json": canonical_json_dumps(chunk.metadata),
        "evidence_json": canonical_json_dumps(evidence),
        "source_system_codes": _source_codes(chunk),
        "document_date": metadata_document_date(chunk.metadata),
        "snapshot_id": source_snapshot_id,
        "embedding": embedding,
    }


class SearchIndexBuilder:
    """Build and publish a complete immutable snapshot without moving its pointer."""

    def __init__(
        self,
        *,
        source: DocumentChunkSource,
        object_store: object,
        cache: SearchSnapshotCache,
        build_root: Path,
        embedding_providers: Mapping[str, EmbeddingProvider] | None = None,
        policy: SearchBuildPolicy | None = None,
        clock: object | None = None,
    ) -> None:
        self._source = source
        self._object_store = object_store
        self._cache = cache
        self._build_root = Path(build_root).resolve(strict=False)
        self._build_root.mkdir(parents=True, exist_ok=True)
        self._providers = dict(embedding_providers or {})
        self._policy = policy or SearchBuildPolicy()
        self._clock = clock

    def _provider(self, request: SearchBuildRequest) -> EmbeddingProvider | None:
        embedding_fields = (
            request.embedding_provider_id,
            request.embedding_model,
            request.embedding_dimensions,
        )
        if request.mode == "fts":
            if any(value is not None for value in embedding_fields):
                raise ContractViolation(
                    "FTS-only builds cannot declare an embedding contract.",
                    code="EMBEDDING_CONTRACT_UNEXPECTED",
                )
            return None
        if any(value is None for value in embedding_fields):
            raise ContractViolation(
                "Hybrid builds require a complete embedding contract.",
                code="EMBEDDING_CONTRACT_REQUIRED",
            )
        provider = self._providers.get(str(request.embedding_provider_id))
        if provider is None:
            raise ContractViolation(
                "The requested embedding provider is unavailable.",
                code="EMBEDDING_PROVIDER_UNAVAILABLE",
            )
        if (
            provider.provider_id != request.embedding_provider_id
            or provider.model != request.embedding_model
            or provider.dimensions != request.embedding_dimensions
        ):
            raise ContractViolation(
                "Embedding provider model or dimensions do not match the build request.",
                code="EMBEDDING_CONTRACT_MISMATCH",
            )
        return provider

    @staticmethod
    def _validate_chunk(chunk: DocumentChunk) -> None:
        if normalize_text(chunk.text) != chunk.text or normalize_text(chunk.title) != chunk.title:
            raise ContractViolation(
                "Canonical document chunks must already be normalized.",
                code="DOCUMENT_CHUNK_NOT_NORMALIZED",
            )
        if not chunk.text or not chunk.chunk_id or not chunk.document_id:
            raise ContractViolation(
                "Canonical document chunk identity and text are required.",
                code="DOCUMENT_CHUNK_INVALID",
            )
        if hash_text(chunk.text) != chunk.content_hash:
            raise IntegrityFailure(
                "Document chunk content hash does not match its text.",
                code="DOCUMENT_CONTENT_HASH_MISMATCH",
            )

    def _write_rows(
        self,
        chunks: Sequence[DocumentChunk],
        dataset_path: Path,
        schema: pa.Schema,
        source_snapshot_id: str,
        provider: EmbeddingProvider | None,
    ) -> int:
        rows: list[dict[str, object]] = []
        embedded_count = 0
        embeddable_positions: list[int] = []
        embeddable_texts: list[str] = []
        for chunk in chunks:
            row = _record(chunk, source_snapshot_id, None)
            rows.append(row)
            if (
                provider is not None
                and chunk.access_class in self._policy.embeddable_access_classes
            ):
                embeddable_positions.append(len(rows) - 1)
                embeddable_texts.append(str(row["search_text"]))
        if provider is not None:
            for start in range(0, len(embeddable_texts), self._policy.embedding_batch_size):
                texts = embeddable_texts[start : start + self._policy.embedding_batch_size]
                vectors = validate_embeddings(
                    provider.embed(texts), len(texts), provider.dimensions
                )
                positions = embeddable_positions[start : start + len(texts)]
                for position, vector in zip(positions, vectors, strict=True):
                    rows[position]["embedding"] = vector
                    embedded_count += 1
        if provider is None:
            for row in rows:
                row.pop("embedding", None)
        batch = pa.RecordBatch.from_pylist(rows, schema=schema)
        mode = "append" if dataset_path.exists() else "create"
        lance.write_dataset(
            pa.Table.from_batches([batch], schema=schema),
            dataset_path,
            mode=mode,
            max_rows_per_group=self._policy.lance_batch_size,
            enable_v2_manifest_paths=True,
            commit_message="cpdi immutable search build",
        )
        return embedded_count

    def _materialize_source(
        self,
        request: SearchBuildRequest,
        context: RunContext,
        dataset_path: Path,
        provider: EmbeddingProvider | None,
    ) -> tuple[int, HashRef, HashRef, str | None]:
        snapshot = self._source.load(request, context)
        if snapshot.source_snapshot_id != request.source_snapshot_id:
            raise ContractViolation(
                "Document source returned a different snapshot.",
                code="SOURCE_SNAPSHOT_MISMATCH",
            )
        if snapshot.source_row_count > self._policy.maximum_rows:
            raise ContractViolation(
                "Document source exceeds the configured search build limit.",
                code="SEARCH_BUILD_ROW_LIMIT_EXCEEDED",
            )
        schema = _schema(None if provider is None else provider.dimensions)
        source_digest = hashlib.sha256()
        revision_ids: set[str] = set()
        seen_chunk_ids: set[str] = set()
        previous_key: tuple[str, int, str] | None = None
        batch: list[DocumentChunk] = []
        indexed = 0
        embedded = 0
        first_probe: str | None = None

        def flush() -> None:
            nonlocal embedded
            if batch:
                embedded += self._write_rows(
                    batch, dataset_path, schema, request.source_snapshot_id, provider
                )
                batch.clear()

        for chunk in snapshot.chunks:
            if indexed >= self._policy.maximum_rows:
                raise ContractViolation(
                    "Document source exceeds the configured search build limit.",
                    code="SEARCH_BUILD_ROW_LIMIT_EXCEEDED",
                )
            self._validate_chunk(chunk)
            key = (chunk.document_id, chunk.ordinal, chunk.chunk_id)
            if previous_key is not None and key <= previous_key:
                raise ContractViolation(
                    "Document chunks are not in deterministic canonical order.",
                    code="DOCUMENT_CHUNK_ORDER_INVALID",
                )
            previous_key = key
            if chunk.chunk_id in seen_chunk_ids:
                raise Conflict("Document chunk IDs must be unique.", code="CHUNK_ID_DUPLICATE")
            seen_chunk_ids.add(chunk.chunk_id)
            revision_ids.add(str(chunk.source_revision_id))
            encoded = canonical_json_dumps(chunk).encode("utf-8")
            source_digest.update(len(encoded).to_bytes(8, "big"))
            source_digest.update(encoded)
            if first_probe is None:
                tokens = TOKEN_RE.findall(chunk.text.casefold())
                if tokens:
                    first_probe = tokens[0]
            batch.append(chunk)
            indexed += 1
            if len(batch) >= self._policy.lance_batch_size:
                flush()
        flush()
        if indexed != snapshot.source_row_count:
            raise IntegrityFailure(
                "Document source row count changed during the build.",
                code="SOURCE_ROW_COUNT_MISMATCH",
            )
        if not dataset_path.exists():
            lance.write_dataset(pa.Table.from_batches([], schema=schema), dataset_path)
        if provider is not None and embedded == 0:
            raise ContractViolation(
                "Hybrid build has no content approved for embedding.",
                code="NO_EMBEDDABLE_CONTENT",
            )
        revisions_hash = hash_json(sorted(revision_ids))
        return (
            indexed,
            HashRef(hex_digest=source_digest.hexdigest()),
            revisions_hash,
            first_probe,
        )

    @staticmethod
    def _create_indexes(
        dataset_path: Path,
        request: SearchBuildRequest,
        *,
        has_vectors: bool,
    ) -> None:
        def dataset() -> lance.LanceDataset:
            return lance.dataset(dataset_path)

        dataset().create_scalar_index(
            "search_text",
            "INVERTED",
            name="search_text_fts_v1",
            replace=False,
            with_position=True,
            language="Spanish",
            stem=False,
            remove_stop_words=False,
            lower_case=True,
            ascii_folding=True,
            format_version="v3",
            index_uuid=_index_uuid(
                request.index_name, request.index_version, "search_text", "INVERTED"
            ),
        )
        for column, index_type in (
            ("access_class", "BITMAP"),
            ("tenant_id", "BITMAP"),
            ("object_type", "BITMAP"),
            ("source_system_codes", "LABEL_LIST"),
            ("document_date", "BTREE"),
        ):
            dataset().create_scalar_index(
                column,
                index_type,
                name=f"{column}_filter_v1",
                replace=False,
                index_uuid=_index_uuid(
                    request.index_name, request.index_version, column, index_type
                ),
            )
        if has_vectors:
            dataset().create_index(
                "embedding",
                "IVF_HNSW_SQ",
                name="embedding_cosine_v1",
                metric="cosine",
                replace=False,
                num_partitions=1,
                index_uuid=_index_uuid(
                    request.index_name, request.index_version, "embedding", "IVF_HNSW_SQ"
                ),
            )

    @staticmethod
    def _validate_dataset(
        dataset_path: Path,
        manifest: SearchIndexManifest,
        *,
        first_probe: str | None,
    ) -> None:
        dataset = lance.dataset(dataset_path)
        if dataset.count_rows() != manifest.indexed_row_count:
            raise IntegrityFailure(
                "Lance row count does not match the build manifest.",
                code="SEARCH_INDEX_ROW_COUNT_MISMATCH",
            )
        indices = {item.name for item in dataset.describe_indices()}
        if "search_text_fts_v1" not in indices:
            raise IntegrityFailure("Lance FTS index is missing.", code="SEARCH_FTS_INDEX_MISSING")
        if manifest.vector_column is not None and "embedding_cosine_v1" not in indices:
            raise IntegrityFailure(
                "Lance vector index is missing.", code="SEARCH_VECTOR_INDEX_MISSING"
            )
        evidence_rows = 0
        for batch in dataset.scanner(columns=["evidence_json"]).to_batches():
            for raw in batch.column(0).to_pylist():
                EvidenceRef.model_validate(json.loads(raw))
                evidence_rows += 1
        if evidence_rows != manifest.indexed_row_count:
            raise IntegrityFailure(
                "Search evidence validation did not cover every indexed row.",
                code="SEARCH_EVIDENCE_INCOMPLETE",
            )
        if first_probe is not None:
            result = dataset.scanner(
                columns=["chunk_id", "_score"],
                full_text_query={"columns": ["search_text"], "query": first_probe},
                limit=1,
                disable_scoring_autoprojection=True,
            ).to_table()
            if result.num_rows < 1:
                raise IntegrityFailure(
                    "Search FTS validation probe returned no rows.",
                    code="SEARCH_FTS_PROBE_FAILED",
                )
        if manifest.vector_column is not None:
            vectors = dataset.scanner(
                columns=["embedding"], filter="embedding IS NOT NULL", limit=1
            ).to_table()
            if vectors.num_rows != 1:
                raise IntegrityFailure(
                    "Search vector validation probe has no vector.",
                    code="SEARCH_VECTOR_PROBE_FAILED",
                )
            vector = vectors.column("embedding")[0].as_py()
            result = dataset.scanner(
                columns=["chunk_id", "_distance"],
                nearest={
                    "column": "embedding",
                    "q": vector,
                    "k": 1,
                    "metric": "cosine",
                    "use_index": True,
                },
                limit=1,
                disable_scoring_autoprojection=True,
            ).to_table()
            if result.num_rows != 1:
                raise IntegrityFailure(
                    "Search vector validation probe returned no rows.",
                    code="SEARCH_VECTOR_PROBE_FAILED",
                )

    def build(self, request: SearchBuildRequest, context: RunContext) -> SearchIndexManifest:
        if context.dry_run:
            raise Conflict(
                "Dry-run search builds cannot publish immutable artifacts.",
                code="DRY_RUN_PUBLICATION_FORBIDDEN",
            )
        validate_identifier(request.index_name, field="index_name")
        validate_identifier(request.index_version, field="index_version")
        expected_prefix = search_snapshot_prefix(request.index_name, request.index_version)
        if request.object_prefix.rstrip("/") + "/" != expected_prefix:
            raise ContractViolation(
                "Search build object prefix is outside the version namespace.",
                code="SEARCH_OBJECT_PREFIX_INVALID",
            )
        provider = self._provider(request)
        run_token = hash_json(
            {
                "pipeline_run_id": str(context.pipeline_run_id),
                "idempotency_key": context.idempotency_key,
            }
        ).hex_digest[:20]
        run_root = (
            self._build_root / f"run-{run_token}" / request.index_name / request.index_version
        )
        if run_root.exists():
            raise Conflict(
                "The run-scoped search build directory already exists.",
                code="SEARCH_BUILD_ALREADY_EXISTS",
            )
        snapshot_root = run_root / "snapshot"
        dataset_path = snapshot_root / DATASET_DIRECTORY_NAME
        snapshot_root.mkdir(parents=True, exist_ok=False)

        indexed, rows_hash, revisions_hash, first_probe = self._materialize_source(
            request, context, dataset_path, provider
        )
        self._create_indexes(dataset_path, request, has_vectors=provider is not None)
        dataset = lance.dataset(dataset_path)
        schema_digest = lance_schema_hash(dataset.schema)
        dataset_digest = tree_hash(dataset_path)
        metadata = SearchSnapshotMetadata(
            index_name=request.index_name,
            index_version=request.index_version,
            source_table_snapshot_id=request.source_snapshot_id,
            source_row_count=indexed,
            indexed_row_count=indexed,
            source_rows_hash=rows_hash.hex_digest,
            source_revision_ids_hash=revisions_hash.hex_digest,
            schema_hash=schema_digest.hex_digest,
            dataset_tree_hash=dataset_digest.hex_digest,
            fts_columns=("search_text",),
            vector_column=None if provider is None else "embedding",
            embedding_provider_id=None if provider is None else provider.provider_id,
            embedding_model=None if provider is None else provider.model,
            embedding_dimensions=None if provider is None else provider.dimensions,
            lance_version=str(lance.__version__),
        )
        metadata_path = snapshot_root / SNAPSHOT_METADATA_NAME
        write_canonical_json(metadata_path, metadata.to_dict())
        metadata_hash, _ = hash_file(metadata_path)

        archive_path = run_root / ARCHIVE_NAME
        local_archive_ref = create_deterministic_archive(snapshot_root, archive_path)
        resolved_prefix = content_addressed_prefix(expected_prefix, local_archive_ref.sha256)
        uploaded_archive_ref = self._object_store.put_file(
            archive_path,
            archive_key(resolved_prefix),
            ObjectMetadata(
                content_type="application/zstd",
                cache_control="private, immutable",
                content_disposition=f'attachment; filename="{ARCHIVE_NAME}"',
            ),
        )
        if uploaded_archive_ref.sha256 != local_archive_ref.sha256:
            raise IntegrityFailure(
                "Uploaded search archive hash changed.", code="SEARCH_ARCHIVE_HASH_MISMATCH"
            )

        provisional_manifest = SearchIndexManifest(
            index_name=request.index_name,
            index_version=request.index_version,
            source_table_snapshot_id=request.source_snapshot_id,
            source_row_count=indexed,
            indexed_row_count=indexed,
            fts_columns=["search_text"],
            vector_column=None if provider is None else "embedding",
            embedding_model=None if provider is None else provider.model,
            embedding_dimensions=None if provider is None else provider.dimensions,
            object_prefix=resolved_prefix,
            manifest_hash=ZERO_HASH,
            built_at=now_utc(self._clock),
        )
        provisional_publication = SearchPublication(
            provisional_manifest,
            uploaded_archive_ref,
            metadata_hash.hex_digest,
        )
        manifest = provisional_manifest.model_copy(
            update={"manifest_hash": hash_json(provisional_publication.signing_payload())}
        )
        publication = SearchPublication(manifest, uploaded_archive_ref, metadata_hash.hex_digest)
        validate_publication(publication)
        publication_path = run_root / PUBLICATION_MANIFEST_NAME
        write_canonical_json(publication_path, publication.to_dict())
        uploaded_manifest_ref = self._object_store.put_file(
            publication_path,
            publication_manifest_key(resolved_prefix),
            ObjectMetadata(content_type="application/json", cache_control="private, immutable"),
        )

        readback_root = run_root / "readback"
        readback_root.mkdir(parents=True, exist_ok=False)
        readback_archive = readback_root / ARCHIVE_NAME
        readback_manifest = readback_root / PUBLICATION_MANIFEST_NAME
        self._object_store.download(uploaded_archive_ref, readback_archive)
        self._object_store.download(uploaded_manifest_ref, readback_manifest)
        if hash_file(readback_archive) != hash_file(archive_path):
            raise IntegrityFailure(
                "Search archive read-back differs from the uploaded artifact.",
                code="SEARCH_ARCHIVE_READBACK_MISMATCH",
            )
        if hash_file(readback_manifest) != hash_file(publication_path):
            raise IntegrityFailure(
                "Search manifest read-back differs from the uploaded artifact.",
                code="SEARCH_MANIFEST_READBACK_MISMATCH",
            )
        restored = self._cache.restore(readback_archive, manifest, uploaded_archive_ref)
        self._validate_dataset(
            restored.path / DATASET_DIRECTORY_NAME,
            manifest,
            first_probe=first_probe,
        )
        return manifest


__all__ = ["SearchIndexBuilder"]
