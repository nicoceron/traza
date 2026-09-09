"""Exercise the deployment contract through the real reader with synthetic data."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from ops.tests.test_promote_existing_evidence import TOOL

from cpdi_contracts import ColumnContract, logical_type_to_arrow
from cpdi_lakehouse import ApprovedViewRegistry, DuckLakeRuntime, LakeReader


@pytest.mark.parametrize(
    "physically_nullable,required_null", [(False, False), (True, False), (True, True)]
)
def test_actual_reader_checks_value_nullability_and_reports_physical_schema(
    tmp_path, physically_nullable, required_null
):
    runtime = DuckLakeRuntime(
        tmp_path / "catalog.sqlite",
        tmp_path / "data",
        table_contracts=[],
        approved_views=[],
        clock=lambda: datetime.now(UTC),
        id_factory=lambda: "synthetic",
        memory_limit_mb=128,
        threads=1,
    )
    connection = runtime.connect(read_only=False)
    reader = LakeReader(connection, ApprovedViewRegistry([]), None)
    try:
        connection.execute("CREATE SCHEMA lake.gold")
        connection.execute("USE lake")
        id_definition = "id VARCHAR" if physically_nullable else "id VARCHAR NOT NULL"
        connection.execute(
            "CREATE TABLE gold.schema_check ("
            + id_definition
            + ", optional_value DOUBLE, revisions VARCHAR[] NOT NULL, "
            "updated_at TIMESTAMPTZ NOT NULL)"
        )
        connection.execute(
            "INSERT INTO gold.schema_check VALUES (?, NULL, ['revision'], CURRENT_TIMESTAMP)",
            [None if required_null else "synthetic"],
        )
        contract = SimpleNamespace(
            columns=[
                ColumnContract(
                    name=name, logical_type=kind, nullable=nullable, description="Synthetic"
                )
                for name, kind, nullable in [
                    ("id", "string", False),
                    ("optional_value", "double", True),
                    ("revisions", "list<string>", False),
                    ("updated_at", "timestamp", False),
                ]
            ]
        )
        before = reader.execute_arrow("SELECT * FROM gold.schema_check")
        assert before.schema.field("id").nullable
        if required_null:
            with pytest.raises(TOOL.NewSourceJobRequired) as error:
                TOOL._validate_gold_schema(reader, "gold.schema_check", contract)
            assert error.value.to_error_detail().code == "PROMOTION_GOLD_NULLABILITY_MISMATCH"
        else:
            receipt = TOOL._validate_gold_schema(reader, "gold.schema_check", contract)
            assert receipt["required_field_null_counts"] == {
                "id": 0,
                "revisions": 0,
                "updated_at": 0,
            }
            assert ("id" in receipt["physical_nullable_columns"]) == physically_nullable
        assert reader.execute_arrow("SELECT * FROM gold.schema_check").equals(before)
    finally:
        reader.close()


def test_public_logical_type_mapper_strictly_rejects_unknown():
    assert str(logical_type_to_arrow("string", strict=True)) == "string"
    with pytest.raises(ValueError, match="UNSUPPORTED_LOGICAL_ARROW_TYPE"):
        logical_type_to_arrow("unrecognized", strict=True)
