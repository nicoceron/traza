#!/usr/bin/env python3
"""Repair complete JSON objects from a truncated concatenated gzip JSONL stream."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import zlib
from pathlib import Path


def decompress_available(data: bytes) -> bytes:
    output = bytearray()
    remaining = data
    while remaining:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            output.extend(decoder.decompress(remaining))
            output.extend(decoder.flush())
        except zlib.error:
            break
        if decoder.unused_data:
            remaining = decoder.unused_data
            continue
        break
    return bytes(output)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    parser.add_argument("--identity-key", default="dataset_id")
    args = parser.parse_args()

    decoded = decompress_available(args.path.read_bytes()).decode("utf-8", errors="strict")
    rows = []
    rejected_tail_lines = 0
    for line in decoded.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            rejected_tail_lines += 1
            continue
        if not isinstance(row, dict) or args.identity_key not in row:
            raise ValueError("recovered JSONL row lacks the required object identity")
        rows.append(row)
    deduplicated = {}
    for row in rows:
        deduplicated[str(row[args.identity_key])] = row
    ordered = list(deduplicated.values())
    with args.path.open("wb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as compressed:
            with io.TextIOWrapper(compressed, encoding="utf-8", newline="\n") as text:
                for row in ordered:
                    text.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                    text.write("\n")
    print(json.dumps({
        "recovered_rows": len(rows),
        "unique_rows": len(ordered),
        "rejected_tail_lines": rejected_tail_lines,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
