"""Derive a review queue from every source-foundation identity, without promoting it.

Only public metadata is retained. Feature data, credentials and sample values are
never copied. The generated stream is paged on the server, not sent to browsers.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit


def records(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            yield json.loads(line)


def normalize(value: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", value.lower()) if unicodedata.category(c) != "Mn"
    )


def safe_url(value):
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
            return None
        if re.search(r"(?:token|key|password|secret|signature)=", url.query, re.I):
            return None
        return value
    except ValueError:
        return None


TOPICS = {
    "urban": (
        r"catast|construcci|edifica|predi|manzana|vivienda|poblacion|"
        r"demograf|uso.*suelo|ordenamiento"
    ),
    "mobility": (
        r"siniestro.*vial|accident.*trans|movilidad|transporte|red vial|carretera|cicloruta"
    ),
    "environment": (
        r"precipitacion|temperatura|calidad.*aire|hidro|climat|"
        r"bosque|deforestacion|cobertura.*tierra"
    ),
    "hazards": r"inundacion|amenaza|vulnerabilidad|riesgo|deslizamiento|sismic|remocion",
    "land": r"aptitud|agrolog|cultivo|suelo|agropec|agric|mineri|energia|solar",
    "access": r"equipamiento|hospital|colegio|escuela|establecimiento.*salud|servicios.*salud",
}
GEO_FIELDS = {
    "the_geom",
    "geometry",
    "geom",
    "shape",
    "multiline",
    "latitud",
    "longitud",
    "latitude",
    "longitude",
    "lat",
    "lon",
    "coordenada_x",
    "coordenada_y",
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build(data: Path, output: Path):
    foundation = data / "source-foundation"
    locators = {}
    for name in ["supplemental/resource-ledger.jsonl.gz", "geospatial/resource-ledger.jsonl.gz"]:
        for row in records(foundation / name):
            urls = row.get("canonical_urls") or [row.get("canonical_url")]
            locators[row["source_identity"]] = next(
                (url for value in urls if (url := safe_url(value))), None
            )
    snapshots = {}
    for row in records(data / "socrata-public-metadata-registry.jsonl.gz"):
        identity = "www.datos.gov.co:" + row["external_id"]
        locators[identity] = safe_url(row.get("canonical_url"))
        snapshots[identity] = (
            (row.get("source_metadata") or {}).get("materialized_snapshot", {}).get("available")
        )
    output.mkdir(parents=True, exist_ok=True)
    total = 0
    counts = collections.Counter()
    topic_counts = collections.Counter()
    seen = set()
    items = []
    # mtime=0 makes identical source inputs produce an identical artifact.
    with (
        (output / "catalog.jsonl.gz").open("wb") as raw,
        gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as target,
    ):
        for row in records(foundation / "resources.jsonl.gz"):
            identity = row["source_identity"]
            if identity in seen:
                raise ValueError(f"Duplicate source identity: {identity}")
            seen.add(identity)
            title = str(row.get("title_untrusted") or identity)[:500]
            kind = str(row.get("resource_kind") or "unknown")
            fields = [str(f) for f in row.get("field_keys", [])]
            topics = [
                key for key, pattern in TOPICS.items() if re.search(pattern, normalize(title))
            ]
            signals = []
            if GEO_FIELDS.intersection(f.lower() for f in fields):
                signals.append("spatial_fields")
            if re.search(
                r"geonetwork|geoservice|wfs|wms|wmts|arcgis|geoportal|shapefile",
                identity + " " + kind,
                re.I,
            ):
                signals.append("geospatial_catalog")
            if topics:
                signals.append("topic_candidate")
            available = snapshots.get(identity)
            storage = (
                "downloaded"
                if available is True
                else "not_downloaded"
                if available is False
                else "unconfirmed"
            )
            item = {
                "id": identity,
                "title": title,
                "kind": kind,
                "publisher": str(row.get("source_system_id") or "unknown"),
                "url": locators.get(identity),
                "current": bool(row.get("current_inventory_present")),
                "geo_candidate": bool(signals),
                "signals": signals,
                "topics": topics,
                "download": storage,
                "review": "pending_review",
                "access": str(row.get("access_status") or "unknown"),
                "fields": fields[:32],
                "field_count": len(fields),
                "gaps": row.get("unresolved", [])[:12],
                "revision": row.get("source_revision_sha256") or row.get("catalog_record_sha256"),
            }
            items.append(item)
            total += 1
            counts[storage] += 1
            counts["geo_candidates"] += bool(signals)
            counts["current"] += item["current"]
            topic_counts.update(topics)
        # Put current resources with spatial evidence before historical references.
        # Every identity remains searchable; ordering never approves a source.
        items.sort(
            key=lambda item: (
                not item["current"],
                "spatial_fields" not in item["signals"],
                "geospatial_catalog" not in item["signals"],
                normalize(item["title"]),
                item["id"],
            )
        )
        for item in items:
            target.write(
                (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
            )
    inputs = [
        foundation / "resources.jsonl.gz",
        foundation / "supplemental/resource-ledger.jsonl.gz",
        foundation / "geospatial/resource-ledger.jsonl.gz",
        data / "socrata-public-metadata-registry.jsonl.gz",
    ]
    manifest = {
        "version": "geo-review/1",
        "scope": "all_source_foundation_identities",
        "total": total,
        "pending_review": total,
        "counts": dict(counts),
        "topics": dict(topic_counts),
        "generated_from": {str(p.relative_to(data)): digest(p) for p in inputs},
        "catalog_sha256": digest(output / "catalog.jsonl.gz"),
        "automatic_approval": False,
    }
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"total": total, "counts": dict(counts), "output": str(output)}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("releases/native_stack_r1/data"))
    parser.add_argument(
        "--output", type=Path, default=Path("releases/native_stack_r1/data/geo-analytics")
    )
    args = parser.parse_args()
    build(args.data, args.output)
