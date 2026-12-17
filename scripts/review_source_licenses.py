"""Reconcile shipped catalog scope with current first-party metadata, without downloading rows."""

import gzip
import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

DATA = Path(__file__).resolve().parents[1] / "releases/native_stack_r1/data"
# SECOP plans/processes/contracts/suppliers, Supersociedades, EVA and tourism.
OBSERVED = (
    "9sue-ezhx",
    "p6dx-8zbt",
    "jbjy-vk9h",
    "qmzu-gj57",
    "6cat-2gcs",
    "uejq-wxrr",
    "thwd-ivmp",
)


def inventory():
    result = {}
    for name in ("socrata-public", "external"):
        file = DATA / f"{name}-metadata-registry.jsonl.gz"
        systems = Counter()
        licenses = Counter()
        queryable = retained = 0
        with gzip.open(file, "rt") as records:
            for line in records:
                row = json.loads(line)
                systems[row["source_system_id"]] += 1
                metadata = row["source_metadata"]
                queryable += int(row["auto_queryable"] is not False)
                retained += int(metadata.get("raw_rows_retained") is not False)
                if name == "socrata-public":
                    view = metadata["literal"].get("socrata_view") or {}
                    licenses[view.get("licenseId") or "unspecified"] += 1
        result[name] = dict(
            total=systems.total(),
            systems=dict(systems),
            license_ids=dict(licenses),
            auto_queryable_or_unknown=queryable,
            raw_rows_retained_or_unknown=retained,
            sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
        )
    return result


def publisher(asset):
    url = f"https://www.datos.gov.co/api/views/{asset}"
    request = Request(
        url, headers={"User-Agent": "Traza/1.0 (+https://traza.nicocerond.workers.dev)"}
    )
    with urlopen(request, timeout=30) as response:  # noqa: S310
        body = response.read(4_000_001)
    if len(body) > 4_000_000:
        raise ValueError("view metadata exceeds limit")
    data = json.loads(body)
    if data["id"] != asset:
        raise ValueError("publisher identity mismatch")
    return dict(
        url=url,
        name=data["name"],
        publisher=data.get("attribution"),
        license_id=data.get("licenseId"),
        terms=(data.get("license") or {}).get("termsLink"),
        sha256=hashlib.sha256(body).hexdigest(),
    )


if __name__ == "__main__":
    registry = inventory()
    live = {}
    for asset in OBSERVED:
        try:
            live[asset] = publisher(asset)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            live[asset] = {"failure": type(exc).__name__, "status": getattr(exc, "code", None)}
    print(
        json.dumps(
            dict(checked_at=datetime.now(UTC).isoformat(), registry=registry, publisher_views=live),
            indent=2,
            ensure_ascii=False,
        )
    )
    if any(
        r["auto_queryable_or_unknown"] or r["raw_rows_retained_or_unknown"]
        for r in registry.values()
    ):
        raise SystemExit("Catalog scope changed. Review automatic access and data retention.")
    approved = {
        "http://creativecommons.org/licenses/by-sa/4.0/legalcode",
        "https://creativecommons.org/licenses/by-sa/4.0/legalcode",
    }
    if any(
        row.get("license_id") != "CC_40_BY_SA" or row.get("terms") not in approved
        for row in live.values()
    ):
        raise SystemExit("Publisher review required")
