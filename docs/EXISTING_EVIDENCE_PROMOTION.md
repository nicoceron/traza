# Promote retained evidence to a new release

`ops/kubernetes/promote-existing-evidence.py` prepares a new, release-bound API activation
without downloading sources again. It is for a coordinated runtime upgrade where the retained
DuckLake Gold state and the currently promoted Company 360 and DANE evidence are expected to stay
unchanged.

The tool does **not** require a Git commit. For a dirty but intentionally captured build context,
the release identity is `kind: content_snapshot`: `sha-` plus the first 40 hexadecimal characters
of the full SHA-256 of the exact Docker context tar. The full 64-character tar digest remains in the
identity receipt and in the new activation evidence. This must not be described as a Git commit.

This is not a replacement for image build, supply-chain, migration, deployment, rollback, or live
API acceptance gates. It never changes Kubernetes, configuration, deployments, SSO, backups, or
source data. The deployment operator owns those operations.

## Required release identity

Create a secret-free JSON receipt on a path mounted into the exact new Dagster runtime:

```json
{
  "schema_version": "1.0",
  "kind": "content_snapshot",
  "release_id": "sha-<first-40-characters-of-context-tar-sha256>",
  "source": {
    "context_tar_path": "/absolute/path/exact-docker-context.tar",
    "context_tar_sha256": "<full-64-character-sha256>"
  },
  "images": {
    "api": {
      "reference": "ghcr.io/nicoceron/col-data-engine/api:sha-<same-40-characters>",
      "content_sha256": "sha256:<full-image-content-sha256>",
      "source_context_tar_sha256": "<same-full-context-tar-sha256>"
    },
    "dagster": {
      "reference": "ghcr.io/nicoceron/col-data-engine/dagster:sha-<same-40-characters>",
      "content_sha256": "sha256:<full-image-content-sha256>",
      "source_context_tar_sha256": "<same-full-context-tar-sha256>"
    }
  }
}
```

`context_tar_path` must identify the exact regular file used to derive the release. The tool streams
and hashes that file, checks the full digest, and checks that its first 40 characters equal the
release suffix. It also requires exact API and Dagster tags for that release plus immutable full
image content hashes. It does not inspect Docker or a registry; the deployment workflow must still
prove that the running pods use those exact image identities. Each image entry must repeat the exact
full context-tar SHA-256, so a mixed-context receipt is invalid.

The retained source/data authority is not moved into Git and is not relabelled. It remains the old,
hash-bound activation artifacts plus their exact current DuckLake snapshots and source revisions.
The new runtime must be able to validate and query those objects before new activation evidence is
written.

## Preparation command

The current accepted activation input is:

```text
/srv/cpdi/work/release-evidence/sha-d94311a28b4b41e02bbce4231f1170c7a2b4360f/activation-manifest-with-dane.json
```

Run the CLI inside the exact new Dagster image/runtime, with the retained state and work volumes
mounted. `CPDI_RELEASE_ID`, `CPDI_STATE_DIR`, and `CPDI_WORK_DIR` must already equal the asserted CLI
values.

```bash
python /app/ops/kubernetes/promote-existing-evidence.py \
  --old-manifest /srv/cpdi/work/release-evidence/sha-d94311a28b4b41e02bbce4231f1170c7a2b4360f/activation-manifest-with-dane.json \
  --old-release sha-d94311a28b4b41e02bbce4231f1170c7a2b4360f \
  --new-release sha-<40-character-context-prefix> \
  --release-identity /absolute/path/release-identity.json \
  --state-dir /srv/cpdi/state \
  --work-dir /srv/cpdi/work
```

The optional `--dane-profile` and `--geography-reference` arguments override the tracked container
paths only when the same pinned artifacts are mounted elsewhere.

The library interface is:

```python
result = promote_existing_evidence(
    old_manifest=old_manifest,
    old_release=old_release,
    new_release=new_release,
    release_identity=release_identity,
    state=PromotionState(
        release_id=new_release,
        state_dir=state_dir,
        work_dir=work_dir,
        reader_factory=reader_factory,
        lake_contracts=lake_contracts,
        promotion_service=resources.object_store,
    ),
    dane_profile=dane_profile,
    geography_reference=geography_reference,
)
```

`promotion_service` must expose the supported `run_stage("release/evidence", payload)` API from the
new runtime. The tool does not construct the analytical activation manifest itself. It also reuses
`ops.runtime.promote_dane_profile.promote` for the combined DANE manifest.

## What is freshly verified

All checks run before the new release directory is claimed:

- the old manifest is schema `1.0`, belongs to the asserted old release, has exactly the six known
  domains, and promotes only `analytical_query` and `geography_profiles`;
- every old promoted artifact matches its recorded SHA-256 and remains in the old release
  directory, except the exact tracked `/app/releases/native_stack_r1/data/dane-market-profile-evidence.json`
  used by the existing DANE promotion workflow; arbitrary outside paths are rejected;
- the new runtime exposes the exact current P15 approved-view registry;
- all ten Company Gold tables have the new runtime's exact schema, current snapshot, and expected
  cumulative merge contract where applicable;
- actual Arrow/physical types are compared with current contracts; required-field null counts are
  measured locally. CTAS physical nullability is reported separately, not claimed as NOT NULL DDL;

The supported `cpdi_contracts.logical_type_to_arrow(logical_type, strict=True)`
entry point lazily resolves Arrow types and rejects unknown logical types. The
operator does not import private schema-export modules. Integration verification
obtains its temporary database through the public `DuckLakeRuntime` API.
- the three release-bearing snapshots are complete and still exactly match financial observations,
  procurement observations, and quality profiles, including row count and schema hash;
- current source revision and P13 quality lineage equals the old activation evidence and contains
  only `pass` or `warning`;
- the retained Company materialization has one approved/source-asserted profile, complete composite
  lineage, review-required candidates/signals, no promoted candidate, and no automatically usable
  candidate;
- all five `validated_source` Company journey queries execute locally through the new runtime's
  closed SQL policy and reader, return their exact declared columns, remain bounded and untruncated,
  emit query evidence/audit events, and reconcile to current Gold row counts;
- the entire pinned DANE provider and DIVIPOLA artifacts pass their built-in coverage/hash contract,
  and fresh local profile reads succeed for both Antioquia (`05`) and Medellín (`05001`) with source
  lineage. No DANE endpoint is called.

Only counts, hashes, release IDs, snapshot references, and safe status values are written into the
fresh acceptance block. Entity values and query rows are not written or printed.

After read-only acceptance passes, the tool atomically claims:

```text
/srv/cpdi/work/release-evidence/<new-release>/
```

It then asks the existing release service to write a fresh analytical artifact and base manifest,
writes a fresh release-scoped DANE evidence artifact, and asks the existing DANE promotion helper to
write `activation-manifest-with-dane.json`. The old release directory is hashed again and must remain
byte-for-byte unchanged. Existing new-release output is never overwritten; a failed partially
created directory stays fail-closed for operator inspection. The tool creates no backup copy.

Success is one secret-free line beginning with:

```text
CPDI_EXISTING_EVIDENCE_PROMOTION_RESULT:{"status":"promoted",...}
```

The returned manifest is a candidate only. The deployment operator must independently verify that
both the new API and Dagster runtime can read its exact hash, then perform the coordinated release and
activation configuration change and live acceptance. Do not point an old runtime at it, and do not
patch configuration when this command fails.

## Failure and bounded rerun decisions

Exit `1` with `status: rejected` means the request or runtime is incompatible: examples include a
wrong release, wrong context/image hash, unsupported schema, changed old artifact bytes, or changed
view/query contract. Fix the identity/build/runtime issue. Do not run a source job merely to silence
that rejection, and never edit a prior `PASS` receipt or release ID.

Exit `2` with `status: new_source_job_required` means retained evidence cannot honestly support the
new activation. Use the safe code to select one bounded recovery action:

- `PROMOTION_SOURCE_*`, `PROMOTION_GOLD_*`, `PROMOTION_QUALITY_*`,
  `PROMOTION_COMPANY_*`, `PROMOTION_SEMANTIC_*`, or
  `PROMOTION_QUERY_GOLD_COUNT_MISMATCH`: run the existing bounded Company/counterparty source-to-Gold
  job once under the new release for the intended materialization, reconcile it, and use the normal
  promotion gates. Do not run a catalog-wide scan or bulk download.
- `PROMOTION_DANE_*`: rebuild/revalidate only the pinned DANE profile bundle and DIVIPOLA reference
  under the new runtime. A remote refetch is not justified unless the pinned source artifact itself
  is absent or fails its recorded hash.
- `PROMOTION_GOLD_READ_FAILED` or `PROMOTION_GOLD_SCHEMA_MISMATCH`: first determine whether the new
  runtime needs its declared migration/compatibility step. Re-running ingestion against an
  incompatible reader or schema is not a safe loop.

Never retry into the same partially created new-release directory. Inspect it; because it was never
configured, it is not active. Build a corrected immutable release identity or perform the explicitly
required bounded job, then use a new exact release ID.

## Isolated verification

```bash
uv run pytest -q ops/tests/test_promote_existing_evidence.py \
  --basetemp artifacts/tmp/release-promotion
uv run ruff check \
  ops/kubernetes/promote-existing-evidence.py \
  ops/tests/test_promote_existing_evidence.py
```
