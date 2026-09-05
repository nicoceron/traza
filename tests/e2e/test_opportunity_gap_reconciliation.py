from releases.native_stack_r1.reconcile_opportunity_gaps import align, canonical_cdge

from cpdi_source_web import extract_external_candidates, scoped_candidate


def test_cdc_socrata_example_is_not_colombian_data_even_when_reachable():
    original = {
        "canonical_url": "https://chronicdata.cdc.gov/d/dttw-5yxu",
        "kind": "socrata_dataset",
        "verification": {"status": "reachable", "http_status": 200},
    }
    result = scoped_candidate(original)
    assert result["kind"] == "foreign_socrata_reference"
    assert result["verification"] == original["verification"]
    assert original["kind"] == "socrata_dataset"
    assert scoped_candidate(result) == result
    links = extract_external_candidates(
        '<a href="https://chronicdata.cdc.gov/d/dttw-5yxu">Data</a>',
        base_url="https://dev.socrata.com/",
    )
    assert links[0]["kind"] == "foreign_socrata_reference"


def test_colombian_source_remains_candidate_not_approved_by_name():
    r = {"canonical_url": "https://www.datos.gov.co/d/abcd-efgh", "kind": "socrata_dataset"}
    assert scoped_candidate(r) == r
    spoof = {**r, "canonical_url": "https://www.datos.gov.co.evil.test/d/abcd-efgh"}
    assert scoped_candidate(spoof)["kind"] == "foreign_socrata_reference"


def test_cdge_identity_dedupe_preserves_all_occurrences_and_conflicts():
    a = {"catalog": "A", "item_id": "1", "value": 3}
    b = {**a, "value": 4}
    result = canonical_cdge([a, a, b, {**a, "catalog": "B"}])
    assert len(result) == 2 and sum(r["occurrence_count"] for r in result) == 4
    assert result[0]["content_conflict"] and result[0]["auto_delete"] is False


def test_current_metadata_does_not_relabel_old_semantic_unknowns():
    current = [
        {"external_id": i, "source_metadata": {"literal": {"socrata_view": {"description": ""}}}}
        for i in ("a", "b")
    ]
    old = [
        {"dataset_id": "a", "evidence_status": "partial", "domains": ["unknown"]},
        {"dataset_id": "removed", "evidence_status": "complete"},
    ]
    result = align(current, old)
    assert result["missing_prior_profiles"] == ["b"]
    assert result["historical_ids_absent_current"] == ["removed"]
    assert result["unknown_semantic_domains"] == 2
    assert result["records"][0]["evidence_status"] == "partial"
    assert all(not r["auto_usable"] for r in result["records"])
