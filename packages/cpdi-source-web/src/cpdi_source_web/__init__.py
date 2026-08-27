"""Pure DANE publication and federated-resource connector."""

from cpdi_source_web.classification import (
    FederatedResourceClassifier,
    canonicalize_web_url,
    is_approved_dane_page,
)
from cpdi_source_web.contracts import (
    HOST_POLICY_REQUIREMENTS,
    SOURCE_DESCRIPTOR,
    TABLE_CONTRACTS,
    WEB_HOST_POLICY_ID,
    WEB_ORCHESTRATION_DESCRIPTOR,
    WEB_SOURCE_DESCRIPTOR,
    WEB_SOURCE_SYSTEM_ID,
    WEB_TABLE_CONTRACTS,
)
from cpdi_source_web.discovery import (
    DaneWebDiscoverer,
    build_discoverer,
    web_external_identity,
)
from cpdi_source_web.html import parse_web_page
from cpdi_source_web.interpretation import WebInterpreter, build_interpreter
from cpdi_source_web.models import (
    FederatedResourceDecision,
    ParsedWebPage,
    WebInteractiveStatus,
    WebLinkEvidence,
    WebPageDocument,
    WebResourceKind,
)
from cpdi_source_web.planning import WebSnapshotPlanner, build_snapshot_planner

__all__ = [
    "HOST_POLICY_REQUIREMENTS",
    "SOURCE_DESCRIPTOR",
    "TABLE_CONTRACTS",
    "WEB_HOST_POLICY_ID",
    "WEB_ORCHESTRATION_DESCRIPTOR",
    "WEB_SOURCE_DESCRIPTOR",
    "WEB_SOURCE_SYSTEM_ID",
    "WEB_TABLE_CONTRACTS",
    "DaneWebDiscoverer",
    "FederatedResourceClassifier",
    "FederatedResourceDecision",
    "ParsedWebPage",
    "WebInteractiveStatus",
    "WebInterpreter",
    "WebLinkEvidence",
    "WebPageDocument",
    "WebResourceKind",
    "WebSnapshotPlanner",
    "build_discoverer",
    "build_interpreter",
    "build_snapshot_planner",
    "canonicalize_web_url",
    "is_approved_dane_page",
    "parse_web_page",
    "web_external_identity",
]
