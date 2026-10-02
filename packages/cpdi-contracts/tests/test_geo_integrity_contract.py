"""The largest admitted restore proof fits its bounded P05 resolution envelope."""

from datetime import UTC, datetime

import pytest

from cpdi_contracts import canonical_json_dumps
from cpdi_contracts.geo_capabilities import GEO_CAPABILITY_IDS
from cpdi_contracts.geo_integrity import GeoArtifactProof, GeoRevisionIntegrityProof
from cpdi_contracts.source_incidents import GeoIntegrityProof, SchemaRestoreProof


def test_maximum_geo_restore_envelope_covers_twenty_incidents_and_distinct_current():
    capability = max(GEO_CAPABILITY_IDS, key=len)
    identity = (2**64 - 1, 2**64 - 1, 2**63 - 1, -(2**63), -(2**63))

    def verified(index, current=False):
        return GeoRevisionIntegrityProof(
            layer_id=capability.removeprefix("geo:"),
            revision_id=f"99991231T2359{index:02d}Z-ffffffffffff",
            spec_sha256="f" * 64,
            manifest_sha256="f" * 64,
            manifest_identity=identity,
            files=[
                GeoArtifactProof(artifact=name, sha256="f" * 64, bytes=2**63 - 1, identity=identity)
                for name in ("features.parquet", "tiles.mbtiles")
            ],
            pointer_identity=identity if current else None,
        )

    now = datetime.max.replace(tzinfo=UTC)
    sources = []
    for index in range(20):
        source = verified(index)
        sources.append(
            GeoIntegrityProof(
                capability_id=capability,
                source_id=f"{capability}:{source.revision_id}",
                expected_schema_sha256="f" * 64,
                revision_id=source.revision_id,
                manifest_sha256="f" * 64,
                observed_at=now,
                verified=source,
            )
        )
    proof = SchemaRestoreProof(
        incident_ids=[str(index).zfill(3) + "f" * 197 for index in range(20)],
        snapshot_sha256="f" * 64,
        started_at=now,
        completed_at=now,
        sources=sources,
        geo_current=verified(20, current=True),
    )
    # These are exactly the three fields retained for each resolution row.
    envelope = {
        "incident_id": "f" * 200,
        "decision_sha256": "f" * 64,
        "proof": proof.model_dump(mode="json"),
    }
    size = len(canonical_json_dumps(envelope).encode())
    assert 16384 < size <= 65536
    with pytest.raises(ValueError):
        SchemaRestoreProof.model_validate(
            proof.model_dump(mode="json")
            | {
                "sources": [*proof.sources, proof.sources[0]],
            }
        )


@pytest.mark.parametrize(
    "identity", [(-1, 1, 1, 1, 1), (1, 2**64, 1, 1, 1), (1, 1, 2**63, 1, 1), (1, 1, 1, 2**63, 1)]
)
def test_file_identity_wire_values_have_finite_physical_bounds(identity):
    with pytest.raises(ValueError):
        GeoArtifactProof(
            artifact="features.parquet", sha256="f" * 64, bytes=identity[2], identity=identity
        )
