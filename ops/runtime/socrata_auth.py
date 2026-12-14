"""Optional Socrata X-App-Token loader for approved https://www.datos.gov.co reads.

Reads the token from a mounted private file (`CPDI_SOCRATA_APP_TOKEN_FILE`) so
interactive and batch Socrata queries avoid shared anonymous IP throttling.
The token is never logged, written to evidence manifests, or sent to any host
other than `www.datos.gov.co`.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

from cpdi_contracts import ContractViolation

APP_TOKEN_FILE_ENV = "CPDI_SOCRATA_APP_TOKEN_FILE"  # noqa: S105 - environment variable name
SOCRATA_ALLOWED_HOST = "www.datos.gov.co"


def load_socrata_app_token(*, error_code: str = "SOCRATA_APP_TOKEN_INVALID") -> str | None:
    """Return the validated optional Socrata app token, or None when unconfigured."""
    raw_path = os.environ.get(APP_TOKEN_FILE_ENV, "").strip()
    if not raw_path:
        return None
    path = Path(raw_path)
    try:
        if path.is_symlink():
            raise ContractViolation("Socrata app token path is unsafe.", code=error_code)
        value = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise ContractViolation("Socrata app token could not be read.", code=error_code) from exc
    if not value or len(value) > 200 or not value.isascii() or any(c.isspace() for c in value):
        raise ContractViolation("Socrata app token is malformed.", code=error_code)
    return value


def socrata_request_headers(
    url: str,
    base_headers: dict[str, str] | None = None,
    *,
    token: str | None = None,
    error_code: str = "SOCRATA_APP_TOKEN_INVALID",
) -> dict[str, str]:
    """Attach X-App-Token exclusively for approved https://www.datos.gov.co URLs."""
    headers = dict(base_headers or {})
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https" or (parsed.hostname or "").rstrip(".").lower() != (
        SOCRATA_ALLOWED_HOST
    ):
        return headers
    resolved = token if token is not None else load_socrata_app_token(error_code=error_code)
    if resolved:
        headers["X-App-Token"] = resolved
    return headers
