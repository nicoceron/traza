"""Write exclusive Trivy reports and enforce the same vulnerability gate as rollout.

No registry push or cluster mutation is performed. Existing reports are never
overwritten, including reports from a failed scan or a rejected image.
"""

# ruff: noqa: S603, S607 -- operator-installed Trivy; validated local image references.
from __future__ import annotations

import argparse
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from ops.kubernetes.snapshot_release.common import (
    PREFIX,
    SERVICES,
    read_json,
    snapshot_directory,
    source_metadata,
    validate_scan,
    write_exclusive,
)


def scan(snapshot: Path) -> dict:
    source = source_metadata(snapshot)
    outputs = [snapshot / f"{service}.trivy.json" for service in SERVICES]
    if (
        any(path.exists() or path.is_symlink() for path in outputs)
        or (snapshot / "image-scan-receipt.json").exists()
    ):
        raise FileExistsError("SCAN_OUTPUT_EXISTS")
    accepted = {}
    for service, path in zip(SERVICES, outputs, strict=True):
        reference = f"{PREFIX}{service}:{source['release_id']}"
        inspection = read_json(snapshot / f"{service}.inspect.json")
        if len(inspection) != 1 or inspection[0].get("RepoTags") != [reference]:
            raise ValueError("SCAN_INSPECT_REFERENCE")
        image = inspection[0]
        labels = image["Config"].get("Labels") or {}
        if (
            image.get("Os") != "linux"
            or image.get("Architecture") != "amd64"
            or labels.get("io.cpdi.source.context-sha256") != source["context_tar_sha256"]
            or labels.get("io.cpdi.source.kind") != "content_snapshot"
        ):
            raise ValueError("SCAN_INSPECT_CONTEXT")
        with path.open("xb") as output:
            subprocess.run(
                ["trivy", "image", "-q", "--scanners", "vuln", "--format", "json", reference],
                stdout=output,
                check=True,
                timeout=1800,
            )
        accepted[service] = validate_scan(
            read_json(path), reference=reference, image_id=image["Id"]
        )
    receipt = {
        "status": "pass",
        "release_id": source["release_id"],
        "policy": "bounded_lan_no_critical_no_fixable_high_no_application_high",
        "accepted_unfixed_os_high": accepted,
        "checked_at": datetime.now(UTC).isoformat(),
    }
    write_exclusive(snapshot / "image-scan-receipt.json", receipt)
    return receipt


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, help="absolute frozen snapshot directory")
    args = parser.parse_args()
    print(json.dumps(scan(snapshot_directory(args.snapshot)), indent=2))


if __name__ == "__main__":
    main()
