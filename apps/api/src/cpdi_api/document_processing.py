"""Composition and execution of quarantined document work.

P05 grants one lease per step; this module performs the step outside any SQLite
transaction (object read, clamd stream, isolated PDF parse or object purge) and
reports the typed outcome back through P05. Local scratch is owner-only and removed
on every exit, including after an abrupt restart.
"""

from __future__ import annotations

import hashlib
import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from cpdi_api.document_intake import DocumentIntake
from cpdi_api.document_scanner import DocumentScanner, load_document_scanner
from cpdi_api.document_text import PdfTextExtractor
from cpdi_contracts import ContractViolation, DependencyCheck, DependencyUnavailable
from cpdi_contracts.documents import (
    DocumentClaim,
    DocumentWorkReceipt,
    DocumentWorkTicket,
    ExtractionOutcome,
    PurgeOutcome,
    ScanOutcome,
    StoredObject,
)

PROCESSING_PREFIX = "work-"


class TenantDocumentStorage(Protocol):
    """P03 TenantDocumentStore capability composed by P22; P20 never imports P03."""

    def reference(
        self, tenant_id: str, document_id: str, sha256: str, size_bytes: int
    ) -> StoredObject: ...

    def put(self, source: Path, stored: StoredObject, media_type: str) -> StoredObject: ...

    def open(self, stored: StoredObject) -> BinaryIO: ...

    def purge(self, stored: StoredObject) -> bool: ...

    def check(self) -> DependencyCheck: ...


@dataclass(frozen=True, slots=True)
class PortalConfiguration:
    """Public HTTPS origin that serves ``/submit``; capability cookies bind to it."""

    public_origin: str
    production: bool = True

    def __post_init__(self) -> None:
        parts = urlsplit(self.public_origin)
        # Plain HTTP is accepted only for a loopback development origin, matching the
        # browser's secure-context rule for localhost; production always needs HTTPS.
        loopback = (
            not self.production
            and parts.scheme == "http"
            and parts.hostname in {"localhost", "127.0.0.1"}
        )
        if (
            (parts.scheme != "https" and not loopback)
            or not parts.hostname
            or parts.username
            or parts.password
            or parts.path
            or parts.query
            or parts.fragment
        ):
            raise ValueError("COUNTERPARTY_PORTAL_ORIGIN_INVALID")


def load_counterparty_portal(environment=None) -> PortalConfiguration | None:
    env = os.environ if environment is None else environment
    origin = env.get("CPDI_COUNTERPARTY_PORTAL_ORIGIN", "").strip()
    production = env.get("CPDI_ENVIRONMENT", "production") == "production"
    return PortalConfiguration(origin, production=production) if origin else None


def _sweep(directory: Path, prefix: str, stale_seconds: int, now: float) -> int:
    removed = 0
    for path in directory.glob(prefix + "*"):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            stat.S_ISREG(info.st_mode) and info.st_mtime <= now - stale_seconds
        ):
            path.unlink(missing_ok=True)
            removed += 1
    return removed


class DocumentProcessor:
    def __init__(
        self,
        application_state: Any,
        store: TenantDocumentStorage | None,
        scanner: DocumentScanner | None,
        extractor: PdfTextExtractor,
        scratch_dir: Path,
        *,
        stale_seconds: int = 900,
        clock=time.time,
    ) -> None:
        self.state = application_state
        self.store = store
        self.scanner = scanner
        self.extractor = extractor
        self.scratch_dir = Path(scratch_dir)
        self.scratch_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.scratch_dir.is_symlink() or not self.scratch_dir.is_dir():
            raise ValueError("DOCUMENT_SCRATCH_DIRECTORY_INVALID")
        _sweep(self.scratch_dir, PROCESSING_PREFIX, stale_seconds, clock())

    def _transaction(self, context, method, *args):
        with self.state.write(context) as session:
            return getattr(session.documents, method)(*args, context)

    def perform(self, claim: DocumentClaim):
        if claim.step in {"purge", "abandon"}:
            if self.store is None:
                return PurgeOutcome(deleted=False, reason_code="DOCUMENT_STORAGE_UNAVAILABLE")
            try:
                return PurgeOutcome(deleted=self.store.purge(claim.object))
            except ContractViolation as error:
                return PurgeOutcome(deleted=False, reason_code=error.to_error_detail().code[:79])
            except Exception:
                return PurgeOutcome(deleted=False, reason_code="OBJECT_STORE_PURGE_FAILED")
        if claim.step == "scan":
            if self.scanner is None:
                return ScanOutcome(outcome="unavailable", reason_code="SCANNER_NOT_CONFIGURED")
            if self.store is None:
                return ScanOutcome(
                    outcome="unavailable",
                    reason_code="DOCUMENT_STORAGE_UNAVAILABLE",
                    retryable=True,
                )
            try:
                with self.store.open(claim.object) as reader:
                    return self.scanner.scan(reader, claim.object.size_bytes)
            except ContractViolation:
                return ScanOutcome(
                    outcome="unavailable", reason_code="STORED_OBJECT_UNAVAILABLE", retryable=True
                )
        return self._extract(claim)

    def _extract(self, claim: DocumentClaim) -> ExtractionOutcome:
        if self.store is None:
            return ExtractionOutcome(status="failed", reason_code="DOCUMENT_STORAGE_UNAVAILABLE")
        path = self.scratch_dir / f"{PROCESSING_PREFIX}{uuid4().hex}.pdf"
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            digest, size = hashlib.sha256(), 0
            try:
                with self.store.open(claim.object) as reader:
                    while chunk := reader.read(1024 * 1024):
                        digest.update(chunk)
                        size += len(chunk)
                        os.write(descriptor, chunk)
            finally:
                os.close(descriptor)
            if (digest.hexdigest(), size) != (claim.object.sha256, claim.object.size_bytes):
                return ExtractionOutcome(status="failed", reason_code="STORED_OBJECT_MISMATCH")
            return self.extractor.extract(path)
        except ContractViolation:
            return ExtractionOutcome(status="failed", reason_code="STORED_OBJECT_UNAVAILABLE")
        except OSError:
            return ExtractionOutcome(status="failed", reason_code="EXTRACTION_SCRATCH_UNAVAILABLE")
        finally:
            path.unlink(missing_ok=True)

    async def execute(self, ticket: DocumentWorkTicket, context) -> DocumentWorkReceipt:
        claim = await run_in_threadpool(self._transaction, context, "claim", ticket)
        if not isinstance(claim, DocumentClaim):
            return claim
        outcome = await run_in_threadpool(self.perform, claim)
        return await run_in_threadpool(self._transaction, context, "complete", claim, outcome)

    def purge_now(self, document_id: str, context) -> None:
        """Finish an authorized deletion immediately; P21 retries if storage fails."""
        claim = self._transaction(context, "claim_purge", document_id)
        if claim is None:
            return
        self._transaction(context, "complete_purge", claim, self.perform(claim))


@dataclass(frozen=True, slots=True)
class TenantDocumentServices:
    store: TenantDocumentStorage | None
    scanner: DocumentScanner | None
    intake: DocumentIntake
    processor: DocumentProcessor
    portal: PortalConfiguration | None

    def require_store(self) -> TenantDocumentStorage:
        if self.store is None:
            raise DependencyUnavailable(
                "Document storage is not configured.", code="DOCUMENT_STORAGE_NOT_CONFIGURED"
            )
        return self.store


def build_tenant_documents(
    application_state, store: TenantDocumentStorage | None, work_dir: Path, environment=None
) -> TenantDocumentServices:
    root = Path(work_dir) / "documents"
    scanner = load_document_scanner(environment)
    return TenantDocumentServices(
        store=store,
        scanner=scanner,
        intake=DocumentIntake(root / "intake"),
        processor=DocumentProcessor(
            application_state, store, scanner, PdfTextExtractor(), root / "processing"
        ),
        portal=load_counterparty_portal(environment),
    )


__all__ = [
    "DocumentProcessor",
    "PortalConfiguration",
    "TenantDocumentServices",
    "TenantDocumentStorage",
    "build_tenant_documents",
    "load_counterparty_portal",
]
