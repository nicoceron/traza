"""P22 per-object immutable R2 evidence, release, and rollup repository.

Provides bounded, content-addressed publication and lazy verified hydration over
the authenticated Cloudflare Worker `/api/origin/*` R2 bridge without exposing
bucket listing, deletion, or raw-NIT organization lookups.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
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
        timeout_seconds: float = 15.0,
    ) -> None:
        normalized = base_url.rstrip("/")
        if not _is_allowed_bridge_url(normalized):
            raise ValueError("TRAZA_INVALID_EVIDENCE_BRIDGE_URL")
        self.base_url = normalized
        self._static_token = token
        self._token_file = token_file
        self._static_node = node
        self._static_generation = generation
        self.timeout_seconds = timeout_seconds

    def _token(self) -> str:
        if self._static_token:
            return self._static_token
        if self._token_file is not None:
            loaded = _read_private_token_file(str(self._token_file))
            if loaded:
                return loaded
        return os.environ.get("TRAZA_CHECKPOINT_TOKEN", "").strip()

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"User-Agent": USER_AGENT}
        if extra:
            headers.update(extra)
        token = self._token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        node = self._static_node or os.environ.get("TRAZA_NODE", "local")
        generation = self._static_generation or os.environ.get("TRAZA_GENERATION", "offline")
        headers["X-Traza-Node"] = node
        headers["X-Traza-Generation"] = generation
        if os.environ.get("TRAZA_PREPARE") == "1":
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

    def __init__(self, transport: R2Transport, *, hmac_key: bytes) -> None:
        if len(hmac_key) < 16:
            raise ValueError("TRAZA_EVIDENCE_HMAC_KEY_TOO_SHORT")
        self.transport = transport
        self._hmac_key = hmac_key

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
        return cls(transport, hmac_key=hmac_key)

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
        extra: dict[str, Any] | None = None,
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
                    return False
                manifest_objects.append(
                    {
                        "key": ref.key.root,
                        "bucket": ref.bucket,
                        "sha256": ref.sha256.hex_digest,
                        "size_bytes": ref.size_bytes,
                        "content_type": ref.content_type or "application/json",
                    }
                )

            stamp = float(time.time() if cached_at is None else cached_at)
            manifest_payload = {
                "version": "r2-evidence-manifest/1",
                "namespace": namespace,
                "root_ref": root_ref.model_dump(mode="json"),
                "objects": manifest_objects,
                "cached_at": stamp,
                "observed_at": observed_at,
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
                return False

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
                    return False

            if cache_key is not None:
                hkey = self.head_key(namespace, cache_key)
                head_payload = canonical_json_dumps(
                    {
                        "version": "r2-cache-head/1",
                        "namespace": namespace,
                        "manifest_sha256": manifest_sha,
                        "cached_at": stamp,
                        "observed_at": observed_at,
                    }
                ).encode("utf-8")
                existing = self.transport.get(hkey, max_bytes=256 * 1024)
                etag = existing.etag if existing is not None else None
                saved = self.transport.put_conditional(hkey, head_payload, etag=etag)
                if saved is None:
                    # One conditional retry if another request advanced the head.
                    refreshed = self.transport.get(hkey, max_bytes=256 * 1024)
                    if refreshed is not None and refreshed.etag != etag:
                        saved = self.transport.put_conditional(
                            hkey, head_payload, etag=refreshed.etag
                        )
                if saved is None:
                    return False
            return True
        except Exception:
            print(
                f"TRAZA_EVIDENCE_PUBLISH_WARN namespace={namespace}",
                file=sys.stderr,
                flush=True,
            )
            return False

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

        with tempfile.TemporaryDirectory(prefix="r2-hydrate-", dir=scratch_dir) as tmpdir:
            work = Path(tmpdir)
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
                local_store.put_file(
                    staged,
                    obj_key,
                    ObjectMetadata(content_type=str(content_type)),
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
