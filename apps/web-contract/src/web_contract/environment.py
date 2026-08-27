"""Allowlisted browser-visible environment contract."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

PUBLIC_ENVIRONMENT_KEYS = frozenset(
    {"NEXT_PUBLIC_CPDI_API_BASE_URL", "NEXT_PUBLIC_CPDI_RELEASE_ID"}
)
FORBIDDEN_KEY_PARTS = (
    "SECRET",
    "PASSWORD",
    "TOKEN",
    "OPENAI",
    "S3",
    "OBJECT_STORE",
    "ADMIN",
    "INTERNAL_CALLBACK",
    "DATABASE",
)


@dataclass(frozen=True, slots=True)
class BrowserEnvironment:
    api_base_url: str
    release_id: str


def validate_browser_environment(
    environment: dict[str, str], *, production: bool
) -> BrowserEnvironment:
    public_keys = {key for key in environment if key.startswith("NEXT_PUBLIC_")}
    if public_keys != PUBLIC_ENVIRONMENT_KEYS:
        raise ValueError("BROWSER_ENVIRONMENT_KEYS_INVALID")
    if any(part in key.upper() for key in environment for part in FORBIDDEN_KEY_PARTS):
        raise ValueError("BROWSER_SECRET_KEY_FORBIDDEN")
    base_url = environment["NEXT_PUBLIC_CPDI_API_BASE_URL"].rstrip("/")
    release_id = environment["NEXT_PUBLIC_CPDI_RELEASE_ID"].strip()
    parsed = urlsplit(base_url)
    if not release_id or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("BROWSER_ENVIRONMENT_VALUE_INVALID")
    if parsed.scheme not in ({"https"} if production else {"http", "https"}):
        raise ValueError("BROWSER_API_SCHEME_INVALID")
    if not parsed.hostname:
        raise ValueError("BROWSER_API_HOST_REQUIRED")
    return BrowserEnvironment(api_base_url=base_url, release_id=release_id)
