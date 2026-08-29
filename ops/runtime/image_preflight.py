"""Fail-closed validation for production release image references."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping

_REQUIRED_IMAGES = (
    "CPDI_API_IMAGE",
    "CPDI_DAGSTER_IMAGE",
    "CPDI_LITESTREAM_IMAGE",
)
_DIGEST_IMAGE = re.compile(
    r"^(?=.{1,255}$)(?!.*://)(?!.*\s)"
    r"(?:[a-z0-9]+(?:[._-][a-z0-9]+)*(?::[0-9]+)?/)*"
    r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
    r"(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?"
    r"@sha256:[0-9a-f]{64}$"
)


class ImagePreflightError(RuntimeError):
    """A release image is missing or is not bound to an immutable digest."""


def validate_release_images(environment: Mapping[str, str] | None = None) -> dict[str, str]:
    """Validate required references without returning or logging their values."""

    env = os.environ if environment is None else environment
    for name in _REQUIRED_IMAGES:
        value = env.get(name, "").strip()
        if not _DIGEST_IMAGE.fullmatch(value):
            raise ImagePreflightError(f"PRODUCTION_IMAGE_DIGEST_REQUIRED:{name}")
    return {"status": "pass", "validated_images": str(len(_REQUIRED_IMAGES))}


def main() -> int:
    try:
        validate_release_images()
    except ImagePreflightError as error:
        print(str(error), file=sys.stderr)
        return 1
    print("PRODUCTION_IMAGE_PREFLIGHT_PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
