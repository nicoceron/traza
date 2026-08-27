"""Provider-injected recursive ArcGIS service-directory discovery."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any, Literal
from urllib.parse import quote, urlsplit, urlunsplit

from cpdi_contracts import (
    ContractViolation,
    DiscoveredResource,
    DiscoveryBatch,
    DiscoveryCursor,
    DiscoveryRequest,
    HashRef,
    SourcePureDependencies,
    canonical_json_hash,
)
from cpdi_source_arcgis.contracts import ARCGIS_SOURCE_DESCRIPTOR, ARCGIS_SOURCE_SYSTEM_ID
from cpdi_source_arcgis.metadata import advertised_ogc_endpoints, layer_profile

type ArcGisDocumentLoader = Callable[[str], Mapping[str, Any] | Awaitable[Mapping[str, Any]]]
type ArcGisNodeKind = Literal["folder", "service", "feature_layer", "table"]

_APPROVED_HOST = "geoportal.dane.gov.co"
_APPROVED_PATH = "/mparcgis/rest/services"


@dataclass(frozen=True, slots=True)
class _Node:
    url: str
    kind: ArcGisNodeKind
    path: str
    parent_external_id: str | None
    depth: int
    server_type: str | None = None
    layer_id: int | None = None

    @classmethod
    def from_state(cls, value: object) -> _Node:
        if not isinstance(value, Mapping):
            raise ContractViolation("Invalid ArcGIS queue node.", code="ARCGIS_BAD_CURSOR")
        try:
            return cls(
                url=str(value["url"]),
                kind=str(value["kind"]),  # type: ignore[arg-type]
                path=str(value["path"]),
                parent_external_id=(
                    str(value["parent_external_id"])
                    if value.get("parent_external_id") is not None
                    else None
                ),
                depth=int(value["depth"]),
                server_type=(
                    str(value["server_type"]) if value.get("server_type") is not None else None
                ),
                layer_id=int(value["layer_id"]) if value.get("layer_id") is not None else None,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ContractViolation(
                "Invalid ArcGIS queue node.", code="ARCGIS_BAD_CURSOR"
            ) from error


def normalize_arcgis_seed(seed: str) -> tuple[str, str]:
    """Return the approved domain and canonical DANE ArcGIS services root."""
    parsed = urlsplit(seed)
    domain = (parsed.hostname or "").lower().rstrip(".")
    path = parsed.path.rstrip("/")
    if (
        parsed.scheme.lower() != "https"
        or domain != _APPROVED_HOST
        or not (path == _APPROVED_PATH or path.startswith(f"{_APPROVED_PATH}/"))
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ContractViolation(
            "ArcGIS seed must be the approved DANE HTTPS services root.",
            code="ARCGIS_BAD_SEED",
        )
    root = urlunsplit(("https", domain, _APPROVED_PATH, "", ""))
    return domain, root


def _safe_path(value: str) -> str:
    path = value.strip().strip("/")
    if not path or any(part in {"", ".", ".."} for part in path.split("/")):
        raise ContractViolation("ArcGIS resource path is unsafe.", code="ARCGIS_BAD_PATH")
    return path


def arcgis_external_identity(
    domain: str,
    kind: ArcGisNodeKind,
    path: str,
    *,
    server_type: str | None = None,
    layer_id: int | None = None,
) -> str:
    """Build a stable domain/path/type identity independent of mutable titles."""
    if kind == "folder":
        return f"{domain}:arcgis:folder:{path or '/'}"
    safe_path = _safe_path(path)
    if kind == "service":
        if not server_type:
            raise ContractViolation("ArcGIS service type is required.", code="ARCGIS_TYPE_REQUIRED")
        return f"{domain}:arcgis:service:{safe_path}/{server_type}"
    if server_type is None or layer_id is None or layer_id < 0:
        raise ContractViolation("ArcGIS layer identity is incomplete.", code="ARCGIS_LAYER_ID")
    return f"{domain}:arcgis:{kind}:{safe_path}/{server_type}:{layer_id}"


class ArcGisDiscoverer:
    """Traverse folders, services, layers, and tables with resumable cycle protection."""

    descriptor = ARCGIS_SOURCE_DESCRIPTOR

    def __init__(
        self,
        dependencies: SourcePureDependencies,
        document_loader: ArcGisDocumentLoader | None = None,
        *,
        max_depth: int = 32,
        max_nodes: int = 50_000,
    ) -> None:
        if not 1 <= max_depth <= 128:
            raise ValueError("ArcGIS max_depth must be between 1 and 128")
        if not 1 <= max_nodes <= 100_000:
            raise ValueError("ArcGIS max_nodes must be between 1 and 100000")
        self._dependencies = dependencies
        self._document_loader = document_loader
        self.max_depth = max_depth
        self.max_nodes = max_nodes

    async def _load(self, url: str) -> Mapping[str, Any]:
        if self._document_loader is None:
            raise ContractViolation(
                "A managed ArcGIS document provider must be injected by composition.",
                code="ARCGIS_DOCUMENT_PROVIDER_REQUIRED",
            )
        result = self._document_loader(url)
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, Mapping):
            raise ContractViolation(
                "ArcGIS provider returned a non-object.", code="ARCGIS_DOCUMENT_SHAPE"
            )
        error = result.get("error")
        if isinstance(error, Mapping):
            source_code = error.get("code")
            raise ContractViolation(
                f"ArcGIS service returned an error object ({source_code}).",
                code="ARCGIS_SERVICE_ERROR",
            )
        return result

    @staticmethod
    def _token(seed: str, state: Mapping[str, Any]) -> str:
        return canonical_json_hash({"connector": "arcgis", "seed": seed, "state": state})

    def _initial_state(self, request: DiscoveryRequest, root: str) -> dict[str, Any]:
        if request.cursor is None:
            return {
                "queue": [
                    asdict(
                        _Node(
                            url=root,
                            kind="folder",
                            path="",
                            parent_external_id=None,
                            depth=0,
                        )
                    )
                ],
                "visited": [],
            }
        state = request.cursor.state
        if request.cursor.token != self._token(request.seed, state):
            raise ContractViolation("ArcGIS cursor integrity failed.", code="ARCGIS_BAD_CURSOR")
        queue = state.get("queue")
        visited = state.get("visited")
        if not isinstance(queue, list) or not isinstance(visited, list):
            raise ContractViolation("ArcGIS cursor shape is invalid.", code="ARCGIS_BAD_CURSOR")
        return {"queue": deepcopy(queue), "visited": list(visited)}

    @staticmethod
    def _service_url(root: str, path: str, server_type: str) -> str:
        return f"{root}/{quote(_safe_path(path), safe='/_-')}/{quote(server_type, safe='_-')}"

    def _children(
        self,
        node: _Node,
        document: Mapping[str, Any],
        *,
        domain: str,
        root: str,
    ) -> list[_Node]:
        children: list[_Node] = []
        if node.depth >= self.max_depth:
            return children
        if node.kind == "folder":
            folders = document.get("folders") or []
            services = document.get("services") or []
            if not isinstance(folders, list) or not isinstance(services, list):
                raise ContractViolation(
                    "ArcGIS directory lists are invalid.", code="ARCGIS_DIRECTORY_SHAPE"
                )
            for folder in folders:
                raw = str(folder).strip().strip("/")
                child_path = (
                    raw
                    if not node.path or raw.startswith(f"{node.path}/")
                    else f"{node.path}/{raw}"
                )
                child_path = _safe_path(child_path)
                children.append(
                    _Node(
                        url=f"{root}/{quote(child_path, safe='/_-')}",
                        kind="folder",
                        path=child_path,
                        parent_external_id=arcgis_external_identity(domain, "folder", node.path),
                        depth=node.depth + 1,
                    )
                )
            for service in services:
                if not isinstance(service, Mapping):
                    continue
                path = _safe_path(str(service.get("name") or ""))
                server_type = str(service.get("type") or "").strip()
                if not server_type:
                    raise ContractViolation(
                        "ArcGIS service type is missing.", code="ARCGIS_TYPE_REQUIRED"
                    )
                children.append(
                    _Node(
                        url=self._service_url(root, path, server_type),
                        kind="service",
                        path=path,
                        parent_external_id=arcgis_external_identity(domain, "folder", node.path),
                        depth=node.depth + 1,
                        server_type=server_type,
                    )
                )
        elif node.kind == "service":
            parent = arcgis_external_identity(
                domain, "service", node.path, server_type=node.server_type
            )
            for field, kind in (("layers", "feature_layer"), ("tables", "table")):
                records = document.get(field) or []
                if not isinstance(records, list):
                    raise ContractViolation(
                        "ArcGIS layer/table list is invalid.", code="ARCGIS_SERVICE_SHAPE"
                    )
                for record in records:
                    if not isinstance(record, Mapping) or not isinstance(record.get("id"), int):
                        continue
                    layer_id = int(record["id"])
                    children.append(
                        _Node(
                            url=f"{node.url}/{layer_id}",
                            kind=kind,
                            path=node.path,
                            parent_external_id=parent,
                            depth=node.depth + 1,
                            server_type=node.server_type,
                            layer_id=layer_id,
                        )
                    )
        return children

    def _resource(
        self, node: _Node, document: Mapping[str, Any], *, domain: str
    ) -> DiscoveredResource:
        external_id = arcgis_external_identity(
            domain,
            node.kind,
            node.path,
            server_type=node.server_type,
            layer_id=node.layer_id,
        )
        literal = deepcopy(dict(document))
        normalized: dict[str, Any] = {
            "directory_path": node.path,
            "node_kind": node.kind,
            "server_type": node.server_type,
        }
        resource_kind = f"arcgis_{node.kind}"
        title = str(document.get("name") or node.path or "DANE ArcGIS services")
        if node.kind == "service":
            normalized["ogc_endpoints"] = [
                {"kind": kind, "url": url}
                for kind, url in advertised_ogc_endpoints(node.url, document)
            ]
        elif node.kind in {"feature_layer", "table"}:
            profile = layer_profile(document, service_url=node.url.rsplit("/", 1)[0])
            normalized.update(
                {
                    "capabilities": list(profile.capabilities),
                    "crs_warning_codes": list(profile.crs_warning_codes),
                    "fields": [asdict(field) for field in profile.fields],
                    "geometry_type": profile.geometry_type,
                    "layer_id": profile.layer_id if profile.layer_id is not None else node.layer_id,
                    "max_record_count": profile.max_record_count,
                    "object_id_field": profile.object_id_field,
                    "query_formats": list(profile.query_formats),
                    "source_crs": profile.source_crs,
                    "supports_order_by": profile.supports_order_by,
                    "supports_pagination": profile.supports_pagination,
                }
            )
        return DiscoveredResource(
            source_system_id=ARCGIS_SOURCE_SYSTEM_ID,
            external_id=external_id,
            canonical_url=self._dependencies.canonicalize_url(node.url),
            resource_kind=resource_kind,
            title=title,
            parent_external_id=node.parent_external_id,
            relation_type="contains" if node.parent_external_id else None,
            source_metadata={"literal": literal, "normalized": normalized},
            access_hint="PUBLIC",
            fingerprint=HashRef(hex_digest=canonical_json_hash(literal)),
        )

    async def discover(self, request: DiscoveryRequest):
        if request.source_system_id != ARCGIS_SOURCE_SYSTEM_ID:
            raise ContractViolation(
                "Discovery source is not ArcGIS.", code="ARCGIS_SOURCE_MISMATCH"
            )
        domain, root = normalize_arcgis_seed(request.seed)
        state = self._initial_state(request, root)
        queue = [_Node.from_state(item) for item in state["queue"]]
        visited = {str(item) for item in state["visited"]}
        resources: list[DiscoveredResource] = []
        cycles_avoided = 0
        depth_limited = 0
        while queue and len(resources) < request.max_items:
            node = queue.pop(0)
            if node.url in visited:
                cycles_avoided += 1
                continue
            if len(visited) >= self.max_nodes:
                raise ContractViolation(
                    "ArcGIS recursive discovery exceeded the node cap.",
                    code="ARCGIS_NODE_LIMIT",
                )
            visited.add(node.url)
            document = await self._load(node.url)
            children = self._children(node, document, domain=domain, root=root)
            if node.depth >= self.max_depth and (
                document.get("folders") or document.get("services") or document.get("layers")
            ):
                depth_limited += 1
            queue.extend(children)
            resources.append(self._resource(node, document, domain=domain))
        terminal = not queue
        cursor = None
        if queue:
            cursor_state: dict[str, Any] = {
                "queue": [asdict(node) for node in queue],
                "visited": sorted(visited),
            }
            cursor = DiscoveryCursor(
                token=self._token(request.seed, cursor_state), state=cursor_state
            )
        yield DiscoveryBatch(
            items=resources,
            next_cursor=cursor,
            terminal=terminal,
            observations={
                "cycles_avoided": cycles_avoided,
                "depth_limited": depth_limited,
                "domain": domain,
                "emitted": len(resources),
                "queue_remaining": len(queue),
                "visited": len(visited),
                "observed_at": self._dependencies.clock.now_utc().isoformat(),
            },
        )


def build_discoverer(dependencies: SourcePureDependencies) -> ArcGisDiscoverer:
    return ArcGisDiscoverer(dependencies)


__all__ = [
    "ArcGisDiscoverer",
    "ArcGisDocumentLoader",
    "arcgis_external_identity",
    "build_discoverer",
    "normalize_arcgis_seed",
]
