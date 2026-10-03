"""The single A-minus-B owner over real captures: exact decimals and closed refusals."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from tests.e2e.dane_profile_stack import (
    capture,
    everything,
    geometry,
    index,
    payload,
    read_context,
    request,
)

from cpdi_contracts import canonical_json_dumps, canonical_json_hash
from cpdi_contracts.geo_briefs import MAX_BRIEF_BYTES
from cpdi_contracts.profile_briefs import (
    PROJECTIONS,
    ProfileBrief,
    ProfileBriefRequest,
    ProfileGroupSnapshot,
    ProfileSnapshot,
    profile_failure,
    profile_rows,
)

GDP = "profile-dane-department-gdp-v2"
ACTIVITY = "profile-dane-department-gdp-activity-v1"
POPULATION = "profile-dane-department-population-v2"
CENU = "profile-dane-department-cenu-v2"
POVERTY = "profile-dane-department-poverty-v1"
CAPITAL = "profile-dane-department-capital-ipc-v1"
VALUE_ADDED = "profile-dane-municipality-value-added-v1"
CITY_IPC = "profile-dane-municipality-ipc-v1"
SNAPSHOT = "profile-dane-national-ipc-snapshot-v1"


def group(projection_id, periods, fields=None, dimensions=()):
    return {
        "projection_id": projection_id,
        "fields": list(fields or PROJECTIONS[projection_id].fields),
        "periods": periods,
        "dimensions": list(dimensions),
    }


def row(brief, projection_id, period, dimension=None):
    return next(
        item
        for item in brief.rows
        if (item.projection_id, item.period, item.dimension) == (projection_id, period, dimension)
    )


def value(item, field):
    return next(entry for entry in item.values if entry.field == field)


def source(release, collection, code, path, period, key=None, dimension=None):
    root = release[collection][code]
    for part in path:
        root = root[part]
    return next(
        entry
        for entry in root
        if entry["period"] == period and (key is None or entry[key] == dimension)
    )


def test_department_pair_uses_exact_decimal_a_minus_b_only_for_compatible_values(tmp_path):
    service = geometry(tmp_path)
    body = request(
        service,
        ["geo-divipola-11", "geo-divipola-05"],
        [
            group(GDP, ["2005", "2025"]),
            group(ACTIVITY, ["2006", "2025"], dimensions=["A", "C"]),
            group(POPULATION, ["2045", "2050"]),
            group(CENU, ["2024"]),
            group(POVERTY, ["2025"]),
        ],
    )
    brief = capture(service, body)
    release = payload()
    for field in PROJECTIONS[GDP].fields:
        left = source(release, "departments", "11", ["gdp"], "2025")[field]
        right = source(release, "departments", "05", ["gdp"], "2025")[field]
        item = value(row(brief, GDP, "2025"), field)
        assert (item.left, item.right, item.status) == (str(left), str(right), "comparable")
        assert Decimal(item.difference) == left - right
    current = value(row(brief, GDP, "2025"), "current_price_cop_billions")
    assert (current.left, current.right, current.difference) == (
        "471209.072",
        "277082.335",
        "194126.737",
    )
    # The first published year has no growth; absence is neither zero nor comparable.
    growth = value(row(brief, GDP, "2005"), "annual_real_growth_percent")
    assert (growth.left, growth.right, growth.difference, growth.status) == (
        None,
        None,
        None,
        "not_comparable",
    )
    assert row(brief, GDP, "2005").left_state == "observed"
    # A published 0.0 is a true zero and remains comparable.
    zero = value(row(brief, ACTIVITY, "2006", "A"), "annual_real_growth_percent")
    assert (zero.left, zero.right, zero.difference, zero.status) == (
        "0.0",
        "0.573",
        "-0.573",
        "comparable",
    )
    share = value(row(brief, ACTIVITY, "2025", "C"), "department_gdp_share_percent")
    assert share.status == "comparable"
    catalog = brief.snapshots[0].catalog.group(ACTIVITY)
    measure = next(
        item for item in catalog.measures if item.field == "department_gdp_share_percent"
    )
    assert measure.label == "Participación en el PIB del propio departamento"
    assert measure.difference_unit == "puntos porcentuales"
    gini = brief.snapshots[0].catalog.group(POVERTY).measures[2]
    assert (gini.field, gini.difference_unit) == ("gini", "diferencia del coeficiente")
    urban = value(row(brief, POPULATION, "2050"), "urban_population")
    total = value(row(brief, POPULATION, "2050"), "total_population")
    assert (urban.left, urban.status) == (None, "not_comparable")
    assert total.status == "comparable" and int(total.difference) == int(total.left) - int(
        total.right
    )
    assert value(row(brief, POPULATION, "2045"), "urban_population").status == "comparable"
    cenu = row(brief, CENU, "2024")
    assert all(item.status == "comparable" for item in cenu.values)
    assert [item.status for item in row(brief, POVERTY, "2025").values] == ["comparable"] * 4


def test_unpublished_scope_capital_context_and_national_context_are_never_differenced(tmp_path):
    service = geometry(tmp_path)
    body = request(
        service,
        ["geo-divipola-11", "geo-divipola-81"],
        [
            group(POVERTY, ["2025"]),
            group(CAPITAL, ["2026-07"]),
            group(SNAPSHOT, ["2026-07"]),
        ],
    )
    brief = capture(service, body)
    poverty = row(brief, POVERTY, "2025")
    assert (poverty.left_state, poverty.right_state) == ("observed", "not_published_for_scope")
    assert {(item.right, item.difference, item.status) for item in poverty.values} == {
        (None, None, "not_comparable")
    }
    capital = row(brief, CAPITAL, "2026-07")
    assert (capital.left_state, capital.right_state) == ("observed", "not_published_for_scope")
    assert capital.values[0].status == "separate_context" and capital.values[0].difference is None
    national = row(brief, SNAPSHOT, "2026-07")
    assert national.right_state is None
    assert [(item.left, item.right, item.status) for item in national.values] == [
        ("0.17", None, "separate_context"),
        ("4.94", None, "separate_context"),
        ("6.03", None, "separate_context"),
    ]
    # National context is retained once, outside both territorial snapshots.
    assert [item.projection_id for item in brief.national_context] == [SNAPSHOT]
    assert all(SNAPSHOT not in [g.projection_id for g in item.groups] for item in brief.snapshots)
    pair = ["geo-divipola-11", "geo-divipola-05"]
    paired = capture(service, request(service, pair, [group(CAPITAL, ["2026-07"])]))
    city = row(paired, CAPITAL, "2026-07").values[0]
    medellin = source(payload(), "departments", "05", ["capital_city_ipc"], "2026-07")
    # Both named capital cities are shown; no departmental difference is implied.
    assert (city.left, city.right, city.difference, city.status) == (
        "0.15",
        str(medellin["monthly_variation_percent"]),
        None,
        "separate_context",
    )


def test_municipal_parent_share_and_published_city_ipc_rules(tmp_path):
    service = geometry(tmp_path)
    groups = [group(VALUE_ADDED, ["2023", "2024"]), group(CITY_IPC, ["2026-07"])]
    across = capture(
        service, request(service, ["geo-divipola-05001", "geo-divipola-11001"], groups)
    )
    shares = value(row(across, VALUE_ADDED, "2024"), "department_value_added_share_percent")
    assert (shares.left, shares.right, shares.difference, shares.status) == (
        "40.277",
        "100.0",
        None,
        "different_parent_denominator",
    )
    nominal = value(row(across, VALUE_ADDED, "2024"), "current_price_cop_billions")
    assert (nominal.difference, nominal.status) == ("-287573.696", "comparable")
    # Composition exists only in 2024; earlier years keep it unavailable.
    early = value(row(across, VALUE_ADDED, "2023"), "primary_activity_cop_billions")
    assert (early.left, early.right, early.status) == (None, None, "not_comparable")
    assert value(row(across, CITY_IPC, "2026-07"), "monthly_variation_percent").status == (
        "comparable"
    )
    within = capture(
        service, request(service, ["geo-divipola-05001", "geo-divipola-05266"], groups)
    )
    same_parent = value(row(within, VALUE_ADDED, "2024"), "department_value_added_share_percent")
    assert (same_parent.difference, same_parent.status) == ("34.706", "comparable")
    unpublished = row(within, CITY_IPC, "2026-07")
    assert (unpublished.left_state, unpublished.right_state) == (
        "observed",
        "not_published_for_scope",
    )
    assert unpublished.values[0].status == "not_comparable"
    quibdo = capture(
        service,
        request(
            service, ["geo-divipola-27001", "geo-divipola-05001"], [group(CITY_IPC, ["2026-07"])]
        ),
    )
    month = row(quibdo, CITY_IPC, "2026-07")
    assert (month.left_state, month.right_state, month.values[0].status) == (
        "no_selected_period",
        "observed",
        "not_comparable",
    )


def test_mixed_levels_cutoffs_order_and_foreign_groups_are_refused(tmp_path):
    service = geometry(tmp_path)
    valid = request(service, ["geo-divipola-11"], [group(GDP, ["2025"])])
    selection = valid.selections[0].model_dump(mode="json")
    municipality = {**selection, "label": "Territorio B", "geography_id": "geo-divipola-11001"}
    base = valid.model_dump(mode="json")
    for change in (
        {"selections": [selection, municipality]},
        {"selections": [selection, {**selection, "label": "Territorio B"}]},
        {
            "selections": [
                selection,
                {**municipality, "geography_id": "geo-divipola-05", "as_of": "2024-12-31"},
            ]
        },
        {"groups": [group(GDP, ["2025", "2024"])]},
        {"groups": [group(GDP, ["2025"], fields=["gini"])]},
        {
            "groups": [
                group(
                    GDP,
                    ["2025"],
                    fields=["chained_volume_cop_billions", "current_price_cop_billions"],
                )
            ]
        },
        {"groups": [group(VALUE_ADDED, ["2024"])]},
        {"groups": [group(SNAPSHOT, ["2026-07"]), group(GDP, ["2025"])]},
        {"groups": [group(ACTIVITY, ["2025"])]},
        {"groups": [group(GDP, ["2025"], dimensions=["A"])]},
    ):
        with pytest.raises(ValidationError):
            ProfileBriefRequest.model_validate({**base, **change})
    # Well-formed but absent from the reviewed descriptor: refused, never substituted.
    for groups in ([group(ACTIVITY, ["2025"], dimensions=["Z"])], [group(GDP, ["2030"])]):
        with pytest.raises(ValueError) as error:
            capture(service, ProfileBriefRequest.model_validate({**base, "groups": groups}))
        assert profile_failure(error.value).to_error_detail().code == (
            "PROFILE_BRIEF_SELECTION_INVALID"
        )


def test_duplicated_keys_are_an_explicit_ambiguous_row_never_a_chosen_value(tmp_path):
    service = geometry(tmp_path)
    body = request(service, ["geo-divipola-11", "geo-divipola-05"], [group(GDP, ["2025"])])
    brief = capture(service, body)
    original = brief.snapshots[0].groups[0]
    duplicated = [*original.rows_json, original.rows_json[0]]
    group_copy = ProfileGroupSnapshot(
        **{
            **original.model_dump(),
            "rows_json": duplicated,
            "rows_sha256": canonical_json_hash(duplicated),
        }
    )
    snapshot = ProfileSnapshot(
        selector=brief.snapshots[0].selector,
        catalog=brief.snapshots[0].catalog,
        groups=[group_copy],
    )
    rows = profile_rows(body, [snapshot, brief.snapshots[1]], [])
    assert rows[0].left_state == "ambiguous_key"
    assert {(item.left, item.difference, item.status) for item in rows[0].values} == {
        (None, None, "not_comparable")
    }
    # A complete pack cannot carry it: the capture differs from the reviewed keys.
    forged = brief.model_dump(mode="json")
    forged["snapshots"][0] = snapshot.model_dump(mode="json")
    forged["rows"] = [item.model_dump(mode="json") for item in rows]
    forged["sha256"] = canonical_json_hash({k: v for k, v in forged.items() if k != "sha256"})
    with pytest.raises(ValidationError):
        ProfileBrief.model_validate(forged)


def test_complete_descriptors_fit_or_refuse_whole_without_truncation(tmp_path):
    service = geometry(tmp_path)
    contracts = index().profile_contracts()
    for territory in ("geo-divipola-11", "geo-divipola-11001"):
        catalog = service.profile_catalog(territory, None, contracts, read_context())
        complete = capture(service, request(service, [territory], everything(catalog)))
        assert len(canonical_json_dumps(complete).encode()) <= MAX_BRIEF_BYTES
        assert sum(len(g.rows_json) for item in complete.snapshots for g in item.groups) + sum(
            len(g.rows_json) for g in complete.national_context
        ) == sum(len(g.observations) for g in catalog.groups)
    catalog = service.profile_catalog("geo-divipola-11", None, contracts, read_context())
    pair = request(service, ["geo-divipola-11", "geo-divipola-05"], everything(catalog))
    with pytest.raises(ValueError) as error:
        capture(service, pair)
    assert profile_failure(error.value).to_error_detail().code == "PROFILE_BRIEF_BOUND_EXCEEDED"
