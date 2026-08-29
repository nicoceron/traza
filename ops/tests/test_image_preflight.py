"""Production image-reference acceptance tests."""

from __future__ import annotations

import pytest
from ops.runtime.image_preflight import ImagePreflightError, validate_release_images


def _valid_environment() -> dict[str, str]:
    return {
        "CPDI_API_IMAGE": "ghcr.io/cpdi/api:r1@sha256:" + "a" * 64,
        "CPDI_DAGSTER_IMAGE": "ghcr.io/cpdi/dagster:r1@sha256:" + "b" * 64,
        "CPDI_LITESTREAM_IMAGE": "cpdi-litestream:r1@sha256:" + "c" * 64,
    }


def test_release_images_require_exact_sha256_references() -> None:
    assert validate_release_images(_valid_environment()) == {
        "status": "pass",
        "validated_images": "3",
    }


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CPDI_API_IMAGE", "ghcr.io/cpdi/api:r1"),
        ("CPDI_DAGSTER_IMAGE", "https://ghcr.io/cpdi/dagster@sha256:" + "b" * 64),
        ("CPDI_LITESTREAM_IMAGE", "cpdi-litestream:r1@sha256:" + "C" * 64),
        ("CPDI_API_IMAGE", ""),
    ],
)
def test_release_images_reject_mutable_or_malformed_references(name: str, value: str) -> None:
    environment = _valid_environment()
    environment[name] = value
    with pytest.raises(ImagePreflightError, match=f"PRODUCTION_IMAGE_DIGEST_REQUIRED:{name}"):
        validate_release_images(environment)
