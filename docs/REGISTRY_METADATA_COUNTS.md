# Socrata metadata and exact-count inventory

The CPDI registry publishes one current source-metadata payload and one exact
row count for every current `www.datos.gov.co` Socrata dataset. A successful
sample proves query access only; it is never a row-count substitute.

The current denominator is taken from a fresh deep-scroll catalog scan at run
time. Assets removed after an earlier scan become explicit withdrawals, and
new assets enter the metadata-and-count requirement; a stale fixed total is not
treated as authoritative.

## Why the old `168` number was wrong

The `registry-resolution/1.0.0` report grouped two different states under
`nonempty_sample_count_unavailable`:

- 50 datasets whose `count(*)` request timed out; and
- 118 changed datasets for which no count request was made.

The resolver tested for a nonempty three-row sample before checking whether a
count had been required. That made the report look resolved even though neither
group had an exact count. The `1.1.0` contract removes that state and requires
`exact_count_observed` for every current countable dataset.

## Metadata meaning

An absent optional source claim is not a missing metadata record. The inventory
preserves the complete source payload and separately records source omissions
such as a blank attribution link, description, category, or license. It never
fabricates those values.

## Recovery policy

`registry_snapshot.py`:

1. recovers successful count-response receipts from the 16 live semantic-audit
   batches;
2. rejects a receipt if the live catalog data revision is newer than the count;
3. overlays later successful live-refresh count receipts;
4. reads platform-generated `row_count` values from Datos Abiertos' public
   Asset Inventory (`uzcf-b9dh`) only when its per-asset data-update timestamp
   exactly matches the live catalog revision;
5. queries any remaining missing or stale counts through SODA3 `count(*)`, then
   the OData inline count and SODA2 fallback;
6. for a whole-table aggregate that exceeds the bounded request window, counts
   a complete set of disjoint timestamp ranges plus nulls and accepts their sum
   only when the source `rowsUpdatedAt` revision is identical before and after;
7. reuses frozen source metadata only while the live metadata revision is
   unchanged; and
8. fetches source metadata only for new or changed metadata revisions.

The process is bounded and resumable, with one worker by default and a hard cap
of four. Checkpoints retain exact counts, response hashes, request status, and
public source metadata; they do not retain sampled dataset rows or credentials.

```sh
.venv/bin/python releases/native_stack_r1/registry_snapshot.py \
  --baseline /path/to/datos-gov-co-datasets.jsonl.gz \
  --live-catalog artifacts/registry-resolution-20260830/live-socrata-catalog.jsonl.gz \
  --live-refresh artifacts/registry-resolution-20260830/live-socrata-refresh.jsonl.gz \
  --audit-root /path/to/luna-semantic-audit-20260826 \
  --output-dir artifacts/registry-snapshot-20260831 \
  --query-live
```

The deliverables are:

- `socrata-metadata-and-counts.jsonl.gz`: full current catalog record, current
  source metadata payload, exact count, timestamps, revision disposition, and
  evidence hashes for each current dataset;
- `socrata-exact-counts.jsonl.gz`: compact count receipt ledger consumed by the
  registry resolver;
- `snapshot-errors.jsonl.gz`: final errors only; and
- `manifest.json` plus `SNAPSHOT_REPORT.md`: denominator, hashes, policies, and
  aggregate source-omission accounting.

Acceptance passes only when metadata and exact-count gaps are both zero.
The registry resolver consumes both the full metadata snapshot and the compact
count ledger. Current datasets must therefore have full observed metadata-key
paths—not merely a keyset hash—before the normalized registry can pass.

The current accepted snapshot covers 8,390 of 8,390 current datasets with full
source payloads and exact row counts. The 3,259 datasets reported with metadata
absences still have their complete source payload; the publisher simply omitted
one or more governed optional claims. Those absences are exposed field by field
instead of being mislabeled as missing metadata.
