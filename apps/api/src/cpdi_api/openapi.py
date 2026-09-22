"""Deterministic, side-effect-free OpenAPI export entrypoint."""

from __future__ import annotations

import argparse
from dataclasses import MISSING
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cpdi_api.app import create_app, export_openapi
from cpdi_api.models import ApiServices
from cpdi_api.services import StaticHealthService
from cpdi_config import ApiSettings


class _Clock:
    def now_utc(self) -> datetime:
        return datetime(2026, 1, 1, tzinfo=UTC)


class _Logger:
    def bind(self, **context: Any) -> _Logger:
        del context
        return self

    def debug(self, event: str, **fields: Any) -> None:
        del event, fields

    info = debug
    warning = debug
    error = debug


def schema_app():
    settings = ApiSettings.model_validate(
        {
            "common": {
                "environment": "test",
                "release_id": "schema-r1",
                "service_name": "cpdi-api",
                "state_dir": "/var/lib/cpdi/state",
                "work_dir": "/var/lib/cpdi/work",
                "cache_dir": "/var/lib/cpdi/cache",
            },
            "edge": {"mode": "direct", "public_base_url": "https://api.cpdi.invalid"},
            "cors_allowed_origins": ["https://app.cpdi.invalid"],
            "catalog_db_path": "/var/lib/cpdi/state/catalog.sqlite",
            "app_db_path": "/var/lib/cpdi/state/app.sqlite",
            "internal_callback_secret_file": "/run/secrets/cpdi-callback",
            "app_token_pepper_file": "/run/secrets/cpdi-token-pepper",
        }
    )
    unavailable = SimpleNamespace()
    fields = {
        name: unavailable
        for name, field in ApiServices.__dataclass_fields__.items()
        if field.default is MISSING
    }
    fields["health"] = StaticHealthService(settings.common.release_id, _Clock())
    fields["logger"] = _Logger()
    return create_app(settings, ApiServices(**fields))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    digest = export_openapi(schema_app(), args.output)
    print(digest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["schema_app"]
