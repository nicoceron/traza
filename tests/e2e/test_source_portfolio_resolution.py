"""Bounded source-family resolution acceptance tests."""

from __future__ import annotations

import gzip
import importlib.util
import json
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "releases" / "native_stack_r1" / "source_portfolio_resolution.py"


def _module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("source_portfolio_resolution", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_source_family_receives_an_explicit_live_disposition(tmp_path: Path) -> None:
    module = _module()
    portfolio = tmp_path / "portfolio.json"
    prior = tmp_path / "prior.json"
    output = tmp_path / "output"
    portfolio.write_text(
        json.dumps(
            {
                "source_portfolio": [
                    {
                        "portfolio_id": "live-source",
                        "source_system_id": "live",
                        "authority": "Authority",
                        "access_mode": "public_api",
                        "discovery_url": "https://live.example/catalog",
                        "status": "activate",
                    },
                    {
                        "portfolio_id": "human-source",
                        "source_system_id": "human",
                        "authority": "Authority",
                        "access_mode": "public_human_download",
                        "discovery_url": "https://human.example/catalog",
                        "status": "activate_metadata_and_aggregates_human_package_import",
                    },
                    {
                        "portfolio_id": "fallback-source",
                        "source_system_id": "fallback",
                        "authority": "Authority",
                        "access_mode": "archive_with_fallback",
                        "discovery_url": "https://broken.example/catalog",
                        "status": "activate_with_source_error_fallback",
                    },
                ]
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    prior.write_text(
        json.dumps(
            {
                "results": [
                    {"portfolio_id": "live-source", "url": "https://live.example/catalog"},
                    {"portfolio_id": "human-source", "url": "https://human.example/catalog"},
                    {
                        "portfolio_id": "fallback-source",
                        "url": "https://broken.example/catalog",
                        "fallback": "https://fallback.example/archive.zip",
                    },
                ]
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    receipts = {
        "https://live.example/catalog": {"status": "ok", "http_status": 200},
        "https://human.example/catalog": {"status": "ok", "http_status": 200},
        "https://broken.example/catalog": {"status": "ok", "http_status": 403},
        "https://fallback.example/archive.zip": {"status": "ok", "http_status": 206},
    }

    manifest = module.resolve_portfolio(
        portfolio_path=portfolio,
        prior_receipt_path=prior,
        output_dir=output,
        probe=lambda url: receipts[url],
        observed_at="2026-08-30T00:00:00Z",
    )
    assert manifest["status"] == "pass"
    assert manifest["counts"] == {
        "portfolio_records": 3,
        "resolution_records": 3,
        "resolution_gaps": 0,
        "missing_prior_receipts": 0,
        "extra_prior_receipts": 0,
    }
    assert manifest["dispositions"] == {
        "fallback_reachable": 1,
        "human_interaction_required": 1,
        "live_reachable": 1,
    }
    with gzip.open(output / "source-family-resolution.jsonl.gz", "rt", encoding="utf-8") as src:
        rows = [json.loads(line) for line in src]
    assert len(rows) == 3
    assert all(row["resolution_status"] == "resolved" for row in rows)
    assert all(row["metadata_names_trusted"] is False for row in rows)
    assert all(row["raw_response_retained"] is False for row in rows)
