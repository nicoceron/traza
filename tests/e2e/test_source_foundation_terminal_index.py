import gzip
import json
import shutil
from pathlib import Path

import pytest
from releases.native_stack_r1.source_foundation_terminal_index import terminal_index_views

pytestmark = pytest.mark.retained_data("source-foundation")


@pytest.fixture
def indexed_terminal(tmp_path):
    source = Path(__file__).resolve().parents[2] / "releases/native_stack_r1/data/source-foundation"
    shutil.copytree(source / "terminal-recovery", tmp_path / "terminal-recovery")
    with gzip.open(source / "resources.jsonl.gz", "rt") as stream:
        records = [
            json.loads(line)
            for line in stream
            if '"terminal_bounded_query"' in line or '"source_native_terminal_count"' in line
        ]
    assert len(records) == 6

    def write(values):
        with gzip.open(tmp_path / "resources.jsonl.gz", "wt") as stream:
            for record in values:
                stream.write(json.dumps(record) + "\n")

    write(records)
    return tmp_path, records, write


def test_real_terminal_receipts_bind_counts_and_bounded_siep(indexed_terminal):
    root, _, _ = indexed_terminal
    tested, counts = terminal_index_views(root)
    assert len(tested) == 2 and len(counts) == 4
    assert counts["www.datos.gov.co:gw2d-7n7y"]["row_count"] == 93989182
    for item in tested.values():
        assert item["rows_observed"] == 3
        assert item["current_revision_verified"] is False
        assert item["whole_dataset_semantics_approved"] is False
        assert item["original_requested_key_recovered"] is False
        assert "siep.dane.gov.co" in item["endpoints"][0]["url"]


@pytest.mark.parametrize("mutation", ["count", "slice", "scope", "owner"])
def test_terminal_root_changes_fail_closed(indexed_terminal, mutation):
    root, records, write = indexed_terminal
    count = next(
        r
        for r in records
        if r.get("row_count_observation", {}).get("source") == "source_native_terminal_count"
    )
    series = next(r for r in records if "terminal_bounded_query" in r)
    if mutation == "count":
        count["row_count_observation"]["row_count"] += 1
    elif mutation == "slice":
        series["terminal_bounded_query"]["original_requested_key_recovered"] = True
    elif mutation == "scope":
        series["whole_resource_usable"] = True
    else:
        records.remove(series)
    write(records)
    with pytest.raises(ValueError, match="TERMINAL_INDEX_"):
        terminal_index_views(root)
