"""P22 per-object immutable R2 evidence, release, and rollup repository.

Provides bounded, content-addressed publication and lazy verified hydration over
the authenticated Cloudflare Worker `/api/origin/*` R2 bridge without exposing
bucket listing or deletion.

Data classification & retention boundary:
  - Approved public-source projections (SECOP II public entities/contracts/plans,
    decision aggregates, and Supersociedades 6cat-2gcs public registry) are stored
    exclusively under private supervisor-authenticated R2 prefixes with no public URLs.
  - Redacted procurement joins (`cache/v1/procurement/head/{hmac}`) mask NITs
    (`******068`) and wrap query keys with private HMAC-SHA256.
  - Private user lookup inputs and raw-NIT organization lookup projections
    (`OrganizationReads.lookup`) are strictly excluded from shared R2.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

from cpdi_contracts import (
    NotFound,
    ObjectKey,
    ObjectMetadata,
    ObjectRef,
    canonical_json_dumps,
)

USER_AGENT = "TrazaEvidence/1.0 (+https://traza.nicocerond.workers.dev)"
MAX_EVIDENCE_OBJECT_BYTES = 2 * 1024 * 1024
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_RELEASE_OBJECT_BYTES = 24 * 1024 * 1024
MAX_BUNDLE_OBJECTS = 16
INTERACTIVE_HTTP_TIMEOUT_SECONDS = 4.0
HYDRATE_DEADLINE_SECONDS = 6.0

VALID_EVIDENCE_NAMESPACES = frozenset({"buyer", "contract", "decision", "procurement"})
VALID_ID_NAMESPACES = frozenset({"buyer", "contract", "decision"})
VALID_HEAD_NAMESPACES = frozenset({"buyer", "decision", "procurement"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_ID_KEY_RE = re.compile(r"^(?:(?:bd|cr)-)?[0-9a-f]{64}$")
_SAFE_KEY_PART = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True)
class RemoteObject:
    data: bytes
    etag: str | None
    content_type: str | None = None


@dataclass(frozen=True)
class HydratedEvidence:
    root_ref: ObjectRef
    cached_at: float
    observed_at: str | None
    manifest_sha256: str
    extra: dict[str, Any]


class R2Transport(Protocol):
    def get(
        self, key: str, *, max_bytes: int = MAX_RELEASE_OBJECT_BYTES
    ) -> RemoteObject | None: ...

    def put_immutable(
        self,
        key: str,
        payload: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> bool: ...

    def put_conditional(
        self,
        key: str,
        payload: bytes,
        *,
        etag: str | None,
        content_type: str = "application/json; charset=utf-8",
    ) -> str | None: ...


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _is_allowed_bridge_url(url: str) -> bool:
    parsed = urlsplit(url)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if parsed.scheme == "https" and parsed.hostname == "traza.nicocerond.workers.dev":
        return parsed.path.rstrip("/") == "/api/origin"
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}:
        return True
    return False


def _read_private_token_file(raw_path: str) -> str | None:
    path = Path(raw_path)
    try:
        st = path.stat()
        if path.is_symlink() or not path.is_file() or (st.st_mode & 0o077):
            return None
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def _read_hmac_key() -> bytes | None:
    for env_key in ("ENTITY_IDENTIFIER_KEY_FILE", "APP_TOKEN_PEPPER_FILE"):
        raw_path = os.environ.get(env_key, "").strip()
        if not raw_path:
            continue
        token = _read_private_token_file(raw_path)
        if token and len(token) >= 16:
            return token.encode("utf-8")
    return None


def _validate_relative_object_key(key: str) -> None:
    if not isinstance(key, str) or not key or key.startswith("/") or "\\" in key:
        raise ValueError("Invalid relative object key")
    parts = key.split("/")
    if any(part in ("", ".", "..") or not _SAFE_KEY_PART.fullmatch(part) for part in parts):
        raise ValueError("Unsafe relative object key segment")


class PublishOutbox:
    """Durable local ledger of evidence bundles awaiting confirmed R2 publication."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_publications (
                    bundle_id TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 1,
                    last_error TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("PRAGMA busy_timeout = 5000")
        return db

    def enqueue(self, bundle_id: str, namespace: str, payload: dict[str, Any], error: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                """
                INSERT INTO pending_publications
                    (bundle_id, namespace, payload_json, created_at, attempts, last_error)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(bundle_id) DO UPDATE SET
                    attempts = pending_publications.attempts + 1,
                    last_error = excluded.last_error
                """,
                (bundle_id, namespace, json.dumps(payload, sort_keys=True), time.time(), error),
            )

    def remove(self, bundle_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM pending_publications WHERE bundle_id = ?", (bundle_id,))

    def list_pending(self, namespace: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            if namespace is None:
                rows = db.execute(
                    "SELECT bundle_id, namespace, payload_json, attempts "
                    "FROM pending_publications ORDER BY created_at ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT bundle_id, namespace, payload_json, attempts "
                    "FROM pending_publications WHERE namespace = ? "
                    "ORDER BY created_at ASC LIMIT ?",
                    (namespace, limit),
                ).fetchall()
        return [
            {
                "bundle_id": row[0],
                "namespace": row[1],
                "payload": json.loads(row[2]),
                "attempts": int(row[3]),
            }
            for row in rows
        ]

    def count(self) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT count(*) FROM pending_publications").fetchone()
            return int(row[0]) if row else 0


class R2HttpTransport:
    """Authenticated HTTP transport talking to Worker `/api/origin/*` without redirects."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        token_file: Path | None = None,
        node: str | None = None,
        generation: str | None = None,
        preparing: bool | None = None,
        timeout_seconds: float = INTERACTIVE_HTTP_TIMEOUT_SECONDS,
    ) -> None:
        normalized = base_url.rstrip("/")
        if not _is_allowed_bridge_url(normalized):
            raise ValueError("TRAZA_INVALID_EVIDENCE_BRIDGE_URL")
        self.base_url = normalized
        self._static_token = token
        self._token_file = token_file
        self._static_node = node
        self._static_generation = generation
        self._static_preparing = preparing
        self.timeout_seconds = timeout_seconds

    def _token(self) -> str:
        if self._static_token:
            return self._static_token
        if self._token_file is not None:
            loaded = _read_private_token_file(str(self._token_file))
            if loaded:
                return loaded
        return os.environ.get("TRAZA_CHECKPOINT_TOKEN", "").strip()

    def _resolved_generation(self) -> str:
        if self._static_generation:
            return self._static_generation
        gen_file = os.environ.get("TRAZA_ACTIVE_GENERATION_FILE", "").strip()
        if gen_file:
            loaded = _read_private_token_file(gen_file)
            if loaded:
                return loaded
        return os.environ.get("TRAZA_GENERATION", "offline")

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"User-Agent": USER_AGENT}
        if extra:
            headers.update(extra)
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        node = self._static_node or os.environ.get("TRAZA_NODE", "local")
        headers["X-Traza-Node"] = node
        headers["X-Traza-Generation"] = self._resolved_generation()
        is_preparing = (
            self._static_preparing
            if self._static_preparing is not None
            else os.environ.get("TRAZA_PREPARE") == "1"
        )
        if is_preparing:
            headers["X-Traza-Prepare"] = "1"
        return headers

    def get(self, key: str, *, max_bytes: int = MAX_RELEASE_OBJECT_BYTES) -> RemoteObject | None:
        req = urllib.request.Request(  # noqa: S310
            f"{self.base_url}/{key.lstrip('/')}",
            method="GET",
            headers=self._headers(),
        )
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=self.timeout_seconds) as resp:
                if resp.status != 200:
                    return None
                data = resp.read(max_bytes + 1)
                if len(data) > max_bytes:
                    raise ValueError("REMOTE_OBJECT_TOO_LARGE")
                return RemoteObject(
                    data=data,
                    etag=resp.headers.get("ETag"),
                    content_type=resp.headers.get("Content-Type"),
                )
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise OSError(f"R2_GET_HTTP_{exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise OSError("R2_GET_TRANSPORT_ERROR") from exc

    def put_immutable(
        self,
        key: str,
        payload: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> bool:
        req = urllib.request.Request(  # noqa: S310
            f"{self.base_url}/{key.lstrip('/')}",
            data=payload,
            method="PUT",
            headers=self._headers(
                {
                    "Content-Type": content_type,
                    "Content-Length": str(len(payload)),
                    "If-None-Match": "*",
                }
            ),
        )
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=self.timeout_seconds) as resp:
                return resp.status == 200
        except urllib.error.HTTPError as exc:
            # 412 means the content-addressed immutable object already exists.
            if exc.code == 412:
                return True
            return False
        except (urllib.error.URLError, TimeoutError, OSError):
            return False

    def put_conditional(
        self,
        key: str,
        payload: bytes,
        *,
        etag: str | None,
        content_type: str = "application/json; charset=utf-8",
    ) -> str | None:
        condition = {"If-Match": etag} if etag else {"If-None-Match": "*"}
        req = urllib.request.Request(  # noqa: S310
            f"{self.base_url}/{key.lstrip('/')}",
            data=payload,
            method="PUT",
            headers=self._headers(
                {
                    "Content-Type": content_type,
                    "Content-Length": str(len(payload)),
                    **condition,
                }
            ),
        )
        try:
            with _NO_REDIRECT_OPENER.open(req, timeout=self.timeout_seconds) as resp:
                if resp.status == 200:
                    return resp.headers.get("ETag")
                return None
        except urllib.error.HTTPError:
            return None
        except (urllib.error.URLError, TimeoutError, OSError):
            return None


class LocalR2Transport:
    """In-process filesystem R2 emulator with create-only and ETag-conditional semantics."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _target(self, key: str) -> Path:
        _validate_relative_object_key(key)
        path = (self.root / key).resolve()
        if path != self.root and self.root not in path.parents:
            raise ValueError("Path escapes local R2 root")
        return path

    @staticmethod
    def _etag(data: bytes) -> str:
        return f'"{hashlib.sha256(data).hexdigest()[:32]}"'

    def get(self, key: str, *, max_bytes: int = MAX_RELEASE_OBJECT_BYTES) -> RemoteObject | None:
        path = self._target(key)
        if not path.is_file():
            return None
        data = path.read_bytes()
        if len(data) > max_bytes:
            raise ValueError("REMOTE_OBJECT_TOO_LARGE")
        return RemoteObject(data=data, etag=self._etag(data))

    def put_immutable(
        self,
        key: str,
        payload: bytes,
        *,
        content_type: str = "application/octet-stream",
    ) -> bool:
        del content_type
        path = self._target(key)
        if path.exists():
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return True

    def put_conditional(
        self,
        key: str,
        payload: bytes,
        *,
        etag: str | None,
        content_type: str = "application/json; charset=utf-8",
    ) -> str | None:
        del content_type
        path = self._target(key)
        if etag is None:
            if path.exists():
                return None
        else:
            if not path.is_file() or self._etag(path.read_bytes()) != etag:
                return None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return self._etag(payload)


class RemoteEvidenceStore:
    """Per-object immutable public evidence & release store backed by R2."""

    def __init__(
        self,
        transport: R2Transport,
        *,
        hmac_key: bytes,
        outbox_path: Path | None = None,
    ) -> None:
        if len(hmac_key) < 16:
            raise ValueError("TRAZA_EVIDENCE_HMAC_KEY_TOO_SHORT")
        self.transport = transport
        self._hmac_key = hmac_key
        self.outbox = PublishOutbox(outbox_path) if outbox_path is not None else None

    @classmethod
    def from_env(cls) -> RemoteEvidenceStore | None:
        bridge_url = os.environ.get("TRAZA_R2_BRIDGE_URL", "").strip()
        if not bridge_url:
            return None
        hmac_key = _read_hmac_key()
        if hmac_key is None:
            return None
        token_file_raw = os.environ.get("TRAZA_EVIDENCE_TOKEN_FILE", "").strip()
        token_file = Path(token_file_raw) if token_file_raw else None
        token = None if token_file else os.environ.get("TRAZA_CHECKPOINT_TOKEN", "").strip()
        if not token and not (token_file and _read_private_token_file(str(token_file))):
            return None
        try:
            transport = R2HttpTransport(bridge_url, token=token, token_file=token_file)
        except ValueError:
            return None
        state_dir = os.environ.get("CPDI_STATE_DIR", "").strip()
        outbox_path = Path(state_dir) / "r2-publish-outbox.sqlite" if state_dir else None
        return cls(transport, hmac_key=hmac_key, outbox_path=outbox_path)

    def head_key(self, namespace: str, cache_key: str) -> str:
        if namespace not in VALID_HEAD_NAMESPACES:
            raise ValueError(f"Unsupported cache head namespace: {namespace}")
        digest = hmac.new(
            self._hmac_key, f"{namespace}:{cache_key}".encode(), hashlib.sha256
        ).hexdigest()
        return f"cache/v1/{namespace}/head/{digest}.json"

    @staticmethod
    def _manifest_key(namespace: str, sha256_hex: str) -> str:
        if namespace not in VALID_EVIDENCE_NAMESPACES or not _SHA256_RE.fullmatch(sha256_hex):
            raise ValueError("Invalid evidence manifest key")
        return f"evidence/v1/{namespace}/manifest/{sha256_hex}.json"

    @staticmethod
    def _blob_key(namespace: str, sha256_hex: str) -> str:
        if namespace not in VALID_EVIDENCE_NAMESPACES or not _SHA256_RE.fullmatch(sha256_hex):
            raise ValueError("Invalid evidence blob key")
        return f"evidence/v1/{namespace}/blob/{sha256_hex}"

    @staticmethod
    def _id_key(namespace: str, id_key: str) -> str:
        if namespace not in VALID_ID_NAMESPACES or not _ID_KEY_RE.fullmatch(id_key):
            raise ValueError("Invalid evidence ID key")
        return f"evidence/v1/{namespace}/id/{id_key}.json"

    def _advance_head_monotonic(
        self,
        hkey: str,
        head_obj: dict[str, Any],
        stamp: float,
    ) -> bool:
        """Conditionally advance a cache head only when newer than the remote head."""
        head_payload = canonical_json_dumps(head_obj).encode("utf-8")
        for _ in range(2):
            existing = self.transport.get(hkey, max_bytes=256 * 1024)
            etag = existing.etag if existing is not None else None
            if existing is not None:
                try:
                    prev = json.loads(existing.data.decode("utf-8"))
                    prev_ts = prev.get("cached_at")
                    prev_inv = prev.get("invalidated_revision")
                    incoming_rev = head_obj.get("source_revision")
                    if (
                        isinstance(prev_inv, str)
                        and isinstance(incoming_rev, str)
                        and prev_inv == incoming_rev
                    ):
                        return True
                    if isinstance(prev_ts, (int, float)) and float(prev_ts) >= stamp:
                        return True
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    pass
            saved = self.transport.put_conditional(hkey, head_payload, etag=etag)
            if saved is not None:
                return True
        return False

    def invalidate_cache_head(
        self,
        namespace: str,
        cache_key: str,
        *,
        invalidated_revision: str,
        invalidated_at: float | None = None,
    ) -> bool:
        """Persist revision-aware invalidation so obsolete remote pages cannot resurrect."""
        if namespace not in VALID_HEAD_NAMESPACES:
            return False
        stamp = float(time.time() if invalidated_at is None else invalidated_at)
        try:
            hkey = self.head_key(namespace, cache_key)
            return self._advance_head_monotonic(
                hkey,
                {
                    "version": "r2-cache-head/1",
                    "namespace": namespace,
                    "invalidated_revision": invalidated_revision,
                    "cached_at": stamp,
                },
                stamp,
            )
        except Exception:
            print(
                f"TRAZA_EVIDENCE_INVALIDATE_WARN namespace={namespace}",
                file=sys.stderr,
                flush=True,
            )
            return False

    def publish_bundle(
        self,
        namespace: str,
        *,
        local_store: Any,
        root_ref: ObjectRef,
        refs: list[ObjectRef],
        cache_key: str | None = None,
        id_key: str | None = None,
        cached_at: float | None = None,
        observed_at: str | None = None,
        source_revision: str | None = None,
        extra: dict[str, Any] | None = None,
        _from_outbox: bool = False,
    ) -> bool:
        """Publish immutable blobs first, manifest second, ID/head pointers last."""
        if namespace not in VALID_EVIDENCE_NAMESPACES:
            raise ValueError(f"Unsupported evidence namespace: {namespace}")
        deduped: list[ObjectRef] = []
        seen_keys: set[str] = set()
        for ref in [root_ref, *refs]:
            if ref.key.root not in seen_keys:
                seen_keys.add(ref.key.root)
                deduped.append(ref)
        if not deduped or len(deduped) > MAX_BUNDLE_OBJECTS:
            return False

        stamp = float(time.time() if cached_at is None else cached_at)
        bundle_id = hashlib.sha256(
            f"{namespace}:{root_ref.key.root}:{root_ref.sha256.hex_digest}".encode()
        ).hexdigest()

        def _record_failure(reason: str) -> bool:
            if self.outbox is not None and not _from_outbox:
                self.outbox.enqueue(
                    bundle_id,
                    namespace,
                    {
                        "root_ref": root_ref.model_dump(mode="json"),
                        "refs": [r.model_dump(mode="json") for r in deduped],
                        "cache_key": cache_key,
                        "id_key": id_key,
                        "cached_at": stamp,
                        "observed_at": observed_at,
                        "source_revision": source_revision,
                        "extra": extra or {},
                    },
                    reason,
                )
            print(
                f"TRAZA_EVIDENCE_PUBLISH_WARN namespace={namespace} reason={reason}",
                file=sys.stderr,
                flush=True,
            )
            return False

        manifest_objects: list[dict[str, Any]] = []
        try:
            for ref in deduped:
                _validate_relative_object_key(ref.key.root)
                if ref.size_bytes <= 0 or ref.size_bytes > MAX_EVIDENCE_OBJECT_BYTES:
                    return False
                with local_store.open_reader(ref) as reader:
                    raw = reader.read(MAX_EVIDENCE_OBJECT_BYTES + 1)
                if (
                    len(raw) != ref.size_bytes
                    or hashlib.sha256(raw).hexdigest() != ref.sha256.hex_digest
                ):
                    return False
                blob_key = self._blob_key(namespace, ref.sha256.hex_digest)
                if not self.transport.put_immutable(
                    blob_key, raw, content_type=ref.content_type or "application/octet-stream"
                ):
                    return _record_failure("blob_put_failed")
                manifest_objects.append(
                    {
                        "key": ref.key.root,
                        "bucket": ref.bucket,
                        "sha256": ref.sha256.hex_digest,
                        "size_bytes": ref.size_bytes,
                        "content_type": ref.content_type or "application/json",
                    }
                )

            manifest_payload = {
                "version": "r2-evidence-manifest/1",
                "namespace": namespace,
                "root_ref": root_ref.model_dump(mode="json"),
                "objects": manifest_objects,
                "cached_at": stamp,
                "observed_at": observed_at,
                "source_revision": source_revision,
                "extra": extra or {},
            }
            manifest_bytes = canonical_json_dumps(manifest_payload).encode("utf-8")
            if len(manifest_bytes) > MAX_MANIFEST_BYTES:
                return False
            manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
            if not self.transport.put_immutable(
                self._manifest_key(namespace, manifest_sha),
                manifest_bytes,
                content_type="application/json; charset=utf-8",
            ):
                return _record_failure("manifest_put_failed")

            if id_key is not None:
                id_payload = canonical_json_dumps(
                    {
                        "version": "r2-evidence-id/1",
                        "namespace": namespace,
                        "id": id_key,
                        "manifest_sha256": manifest_sha,
                        "root_key": root_ref.key.root,
                    }
                ).encode("utf-8")
                if not self.transport.put_immutable(
                    self._id_key(namespace, id_key),
                    id_payload,
                    content_type="application/json; charset=utf-8",
                ):
                    return _record_failure("id_put_failed")

            if cache_key is not None:
                hkey = self.head_key(namespace, cache_key)
                head_obj: dict[str, Any] = {
                    "version": "r2-cache-head/1",
                    "namespace": namespace,
                    "manifest_sha256": manifest_sha,
                    "cached_at": stamp,
                    "observed_at": observed_at,
                }
                if source_revision is not None:
                    head_obj["source_revision"] = source_revision
                if not self._advance_head_monotonic(hkey, head_obj, stamp):
                    return _record_failure("head_put_failed")

            if self.outbox is not None:
                self.outbox.remove(bundle_id)
                if not _from_outbox:
                    self.drain_outbox(namespace, local_store, limit=5)
            return True
        except Exception:
            return _record_failure("transport_exception")

    def pending_publication_count(self) -> int:
        return self.outbox.count() if self.outbox is not None else 0

    def drain_outbox(self, namespace: str, local_store: Any, *, limit: int = 10) -> int:
        """Retry previously failed publications for one namespace."""
        if self.outbox is None:
            return 0
        flushed = 0
        for item in self.outbox.list_pending(namespace=namespace, limit=limit):
            payload = item["payload"]
            try:
                root_ref = ObjectRef.model_validate(payload["root_ref"])
                refs = [ObjectRef.model_validate(r) for r in payload["refs"]]
            except Exception:
                self.outbox.remove(item["bundle_id"])
                continue
            ok = self.publish_bundle(
                namespace,
                local_store=local_store,
                root_ref=root_ref,
                refs=refs,
                cache_key=payload.get("cache_key"),
                id_key=payload.get("id_key"),
                cached_at=payload.get("cached_at"),
                observed_at=payload.get("observed_at"),
                source_revision=payload.get("source_revision"),
                extra=payload.get("extra"),
                _from_outbox=True,
            )
            if ok:
                flushed += 1
        return flushed

    def _hydrate_manifest(
        self,
        namespace: str,
        manifest_sha: str,
        local_store: Any,
        *,
        scratch_dir: Path,
        cached_at_override: float | None = None,
    ) -> HydratedEvidence | None:
        if not _SHA256_RE.fullmatch(manifest_sha):
            return None
        remote_manifest = self.transport.get(
            self._manifest_key(namespace, manifest_sha), max_bytes=MAX_MANIFEST_BYTES
        )
        if remote_manifest is None:
            return None
        if hashlib.sha256(remote_manifest.data).hexdigest() != manifest_sha:
            return None
        parsed = json.loads(remote_manifest.data.decode("utf-8"))
        if (
            not isinstance(parsed, dict)
            or parsed.get("version") != "r2-evidence-manifest/1"
            or parsed.get("namespace") != namespace
        ):
            return None
        objects = parsed.get("objects")
        if not isinstance(objects, list) or not (1 <= len(objects) <= MAX_BUNDLE_OBJECTS):
            return None
        root_ref = ObjectRef.model_validate(parsed["root_ref"])
        scratch_dir.mkdir(parents=True, exist_ok=True)

        # Stage and verify EVERY missing blob before installing ANY object, and
        # install the root object LAST so an interrupted hydration never leaves
        # a dangling root that blocks later ID repair.
        with tempfile.TemporaryDirectory(prefix="r2-hydrate-", dir=scratch_dir) as tmpdir:
            work = Path(tmpdir)
            staged_entries: list[tuple[bool, ObjectKey, Path, str]] = []
            for idx, entry in enumerate(objects):
                if not isinstance(entry, dict):
                    return None
                rel_key = entry.get("key")
                expected_sha = entry.get("sha256")
                expected_size = entry.get("size_bytes")
                content_type = entry.get("content_type") or "application/octet-stream"
                if (
                    not isinstance(rel_key, str)
                    or not isinstance(expected_sha, str)
                    or not _SHA256_RE.fullmatch(expected_sha)
                    or type(expected_size) is not int
                    or not (1 <= expected_size <= MAX_EVIDENCE_OBJECT_BYTES)
                ):
                    return None
                _validate_relative_object_key(rel_key)
                obj_key = ObjectKey(rel_key)
                try:
                    stat = local_store.stat(obj_key)
                    if (
                        stat.sha256 is not None
                        and stat.sha256.hex_digest == expected_sha
                        and stat.size_bytes == expected_size
                    ):
                        continue
                except NotFound:
                    pass
                blob = self.transport.get(
                    self._blob_key(namespace, expected_sha),
                    max_bytes=MAX_EVIDENCE_OBJECT_BYTES,
                )
                if blob is None:
                    return None
                if (
                    len(blob.data) != expected_size
                    or hashlib.sha256(blob.data).hexdigest() != expected_sha
                ):
                    return None
                staged = work / f"obj-{idx}.bin"
                staged.write_bytes(blob.data)
                is_root = rel_key == root_ref.key.root
                staged_entries.append((is_root, obj_key, staged, str(content_type)))

            # Install companion objects first, root object last.
            staged_entries.sort(key=lambda item: item[0])
            for _is_root, obj_key, staged, content_type in staged_entries:
                local_store.put_file(
                    staged,
                    obj_key,
                    ObjectMetadata(content_type=content_type),
                )

        cached_at = float(parsed["cached_at"] if cached_at_override is None else cached_at_override)
        observed_at = parsed.get("observed_at")
        extra = parsed.get("extra") if isinstance(parsed.get("extra"), dict) else {}
        return HydratedEvidence(
            root_ref=root_ref,
            cached_at=cached_at,
            observed_at=observed_at if isinstance(observed_at, str) else None,
            manifest_sha256=manifest_sha,
            extra=extra,
        )

    def hydrate_by_cache_key(
        self,
        namespace: str,
        cache_key: str,
        local_store: Any,
        *,
        scratch_dir: Path,
        max_age_seconds: float | None = None,
        now: float | None = None,
    ) -> HydratedEvidence | None:
        try:
            remote_head = self.transport.get(
                self.head_key(namespace, cache_key), max_bytes=256 * 1024
            )
            if remote_head is None:
                return None
            head = json.loads(remote_head.data.decode("utf-8"))
            if (
                not isinstance(head, dict)
                or head.get("version") != "r2-cache-head/1"
                or head.get("namespace") != namespace
            ):
                return None
            # An explicitly invalidated cache head must never resurrect obsolete data.
            if head.get("invalidated_revision") is not None:
                return None
            manifest_sha = head.get("manifest_sha256")
            cached_at = head.get("cached_at")
            if not isinstance(manifest_sha, str) or not isinstance(cached_at, (int, float)):
                return None
            if max_age_seconds is not None:
                current = time.time() if now is None else now
                age = current - float(cached_at)
                if not (0 <= age < max_age_seconds):
                    return None
            return self._hydrate_manifest(
                namespace,
                manifest_sha,
                local_store,
                scratch_dir=scratch_dir,
                cached_at_override=float(cached_at),
            )
        except Exception:
            print(
                f"TRAZA_EVIDENCE_HYDRATE_WARN namespace={namespace}",
                file=sys.stderr,
                flush=True,
            )
            return None

    async def hydrate_by_cache_key_async(
        self,
        namespace: str,
        cache_key: str,
        local_store: Any,
        *,
        scratch_dir: Path,
        max_age_seconds: float | None = None,
        now: float | None = None,
        timeout_seconds: float = HYDRATE_DEADLINE_SECONDS,
    ) -> HydratedEvidence | None:
        """Non-blocking bounded wrapper so R2 hydration never starves the asyncio loop."""
        try:
            async with asyncio.timeout(timeout_seconds):
                return await asyncio.to_thread(
                    self.hydrate_by_cache_key,
                    namespace,
                    cache_key,
                    local_store,
                    scratch_dir=scratch_dir,
                    max_age_seconds=max_age_seconds,
                    now=now,
                )
        except TimeoutError:
            print(
                f"TRAZA_EVIDENCE_HYDRATE_TIMEOUT namespace={namespace}",
                file=sys.stderr,
                flush=True,
            )
            return None

    def hydrate_by_id(
        self,
        namespace: str,
        id_key: str,
        local_store: Any,
        *,
        scratch_dir: Path,
    ) -> HydratedEvidence | None:
        try:
            remote_id = self.transport.get(self._id_key(namespace, id_key), max_bytes=256 * 1024)
            if remote_id is None:
                return None
            pointer = json.loads(remote_id.data.decode("utf-8"))
            if (
                not isinstance(pointer, dict)
                or pointer.get("version") != "r2-evidence-id/1"
                or pointer.get("namespace") != namespace
                or pointer.get("id") != id_key
            ):
                return None
            manifest_sha = pointer.get("manifest_sha256")
            if not isinstance(manifest_sha, str):
                return None
            return self._hydrate_manifest(
                namespace, manifest_sha, local_store, scratch_dir=scratch_dir
            )
        except Exception:
            print(
                f"TRAZA_EVIDENCE_ID_HYDRATE_WARN namespace={namespace}",
                file=sys.stderr,
                flush=True,
            )
            return None
