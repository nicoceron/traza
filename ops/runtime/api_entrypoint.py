"""Fail-closed API process entrypoint used by the Compose image."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from cpdi_api import build_runtime_services, create_app
from cpdi_config import load_api_settings


class JsonLogger:
    def _write(self, level: str, event: str, **fields: Any) -> None:
        print(
            json.dumps(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "level": level,
                    "service": "api",
                    "component": "runtime",
                    "package_id": "P22",
                    "operation": event,
                    "status": fields.pop("status", "ok"),
                    **fields,
                },
                sort_keys=True,
                default=str,
            ),
            flush=True,
        )

    def info(self, event: str, **fields: Any) -> None:
        self._write("INFO", event, **fields)

    def debug(self, event: str, **fields: Any) -> None:
        self._write("DEBUG", event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._write("WARNING", event, **fields)

    def error(self, event: str, **fields: Any) -> None:
        self._write("ERROR", event, **fields)


settings = load_api_settings()
logger = JsonLogger()
services = build_runtime_services(settings, logger)
app = create_app(settings, services)
