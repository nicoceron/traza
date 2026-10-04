# Retained tables

A retained table is one public dataset copied into the data node's store and
kept fresh: a reviewed **definition**, a **loader** that reads the source, and
**versioned revisions** that the API reads. Every source follows the same path;
the six SECOP II datasets are the first.

| Table | Dataset | Refresh | Row key |
| --- | --- | --- | --- |
| `secop.processes` | `p6dx-8zbt` | full snapshot, skipped when unchanged; nightly | content hash (repeats get `-2`, `-3`…) |
| `secop.contracts` | `jbjy-vk9h` | full snapshot; nightly | `contract_id`, newest `updated_on` wins |
| `secop.plans` | `9sue-ezhx` | full snapshot of `annio >= 2022`; evening | content hash |
| `secop.contract_changes` | `u8cx-r425` | incremental by `:updated_at`, weekly full; evening | content hash |
| `secop.bids` | `hgi6-6wh3` | incremental, weekly full; nightly | content hash |
| `secop.suppliers` | `qmzu-gj57` | incremental, weekly full; nightly | `supplier_code` |

## Where things are

| Piece | Code |
| --- | --- |
| Definition format | `packages/cpdi-lakehouse/src/cpdi_lakehouse/table_definitions.py` |
| Key normalisers (DuckDB macros) | `packages/cpdi-lakehouse/src/cpdi_lakehouse/table_keys.py` |
| Build (CSV pages → revision files) | `packages/cpdi-lakehouse/src/cpdi_lakehouse/table_build.py` |
| Store, pointer and refresh journal | `packages/cpdi-lakehouse/src/cpdi_lakehouse/table_store.py` |
| Manifest and journal contracts | `packages/cpdi-contracts/src/cpdi_contracts/retained_tables.py` |
| Socrata binding and SoQL plans | `packages/cpdi-source-socrata/src/cpdi_source_socrata/retained.py` |
| The six SECOP definitions | `packages/cpdi-source-socrata/src/cpdi_source_socrata/secop_tables.py` |
| DIVIPOLA reference and aliases | `packages/cpdi-geography/src/cpdi_geography/divipola_names.py` |
| CLI and Socrata acquisition | `ops/runtime/retained_tables.py` |
| CronJobs and one-table Job | `ops/kubernetes/retained-tables-{nightly,evening,refresh}.yaml` |
| Recorded 50-row fixtures | `fixtures/sources/socrata/secop/<table_id>/` |

## The store

The API pod mounts the data volume at `/srv/cpdi`; the store root is
`/srv/cpdi/work/tables` (`CPDI_RETAINED_TABLES_ROOT` for readers):

```
<table_id>/current.json                      {"revision_id", "manifest_sha256"}
<table_id>/revisions/<UTC>-<sha12>/
    manifest.json     signed: definition hash, normaliser hash, source revision
                      (rowsUpdatedAt, X-SODA2-Truth-Last-Modified), per-window
                      counts and hashes, quality counts, file bytes and hashes,
                      licence, the column dictionary
    raw.parquet       every fetched column as source text, plus row_key,
                      row_hash and window_id
    rows.parquet      typed and normalised mapped columns, sorted, zstd
    serving.duckdb    the sorted table, sorted copies, Spanish full-text index
    changes.parquet   row_key added / changed / removed against the previous revision
.refresh.lock   .runs/<table_id>/<run_id>/   .spool/   .staging/
```

* A revision is built in `.staging`, re-hashed, renamed into `revisions/` and
  only then named by `current.json` (atomic replace). A killed or failed run
  never touches `current.json`; the next run settles its journal entry and
  removes its scratch files. Two revisions are kept.
* Readers check the manifest signature and each file's identity (regular,
  canonical path, manifest size). `status --verify` re-hashes every file.
* A revision is served only while its definition hash, normaliser hash and
  DIVIPOLA reference match the code: a changed definition retires it until the
  next refresh rebuilds it.
* Every source row is accounted for: `raw_rows` equals the source count in
  every year window, and `rows + superseded + rejected = raw_rows`.
* The geographic refresh and this refresh share the node lock
  `/srv/cpdi/work/locks/heavy-jobs.lock`; tables run one at a time.
* Builds stream from one Parquet file to the next inside a 1.5 GiB DuckDB
  limit; only the sorts, the change join and the full-text index spill to
  the data volume. A key that needs a reference table (DIVIPOLA) is
  resolved once per distinct label and joined: a per-row correlated
  subquery makes DuckDB buffer every column of every row first (55 GB of
  temporary files in 17 minutes on the processes table), and a test fails
  if a per-row expression holds one.

This path deliberately bypasses `SnapshotRunner`, `RawPreservationService`, the
DuckLake runtime, `LakeWriter` and `TableContract` commits, the dlt bridge,
Dagster scheduling and the `PublicReadCache` budgets. Those register parts in
the SQLite catalogue and copy multi-gigabyte bodies into the object store
without pruning; a retained table is one bounded directory per revision.

## Definitions

A definition lists every source field exactly once, in the publisher's order:

```python
SECOP_BIDS = TableDefinition(
    table_id="secop.bids",
    title="SECOP II - Proponentes por proceso",
    description="Suppliers that submitted an offer to a SECOP II process.",
    grain="offer by a supplier to a process; a supplier can appear more than once",
    source=SocrataSource(
        dataset_id="hgi6-6wh3",
        title=...,
        publisher=...,
        licence="CC-BY-SA-4.0",
        licence_id="CC_40_BY_SA",
    ),
    row_key=ContentKey(),
    refresh=Incremental(),
    windows=YearWindows("fecha_publicaci_n", 2015),
    sort_by=("process_id",),
    fields=(
        col("id_procedimiento", "text", "process_id", "text", "Process id", required=True),
        col("nit_proveedor", "text", "bidder_nit", "text", "Bidder NIT", key=NitKey()),
        keep("descripcion_documentos", "text"),  # passthrough: raw text only
        drop("correo", "text", "personal contact data"),  # never requested
        ...,
    ),
)
```

* `col(...)` maps a field to a typed column (`text`, `integer`, `number`,
  `money`, `boolean`, `date`, `local_timestamp`, `url`, `month_date`) and can
  give it a standard key: `NitKey`, `UnspscKey`, `UnspscListKey`,
  `DepartmentKey`, `MunicipalityKey`, `MunicipalityCodeKey`.
* `keep(...)` fetches a field into `raw.parquet` without a meaning.
* `drop(...)` excludes a field with a reason. Personal data (names, identity
  numbers, phones, e-mails and addresses of officials, representatives and
  contacts; bank accounts) is always dropped and is never downloaded: the
  `$select` lists only mapped and passthrough fields.
* A field the publisher adds later is not requested until someone classifies
  it; `check-schema` reports it as `drift` and the manifest lists it.
* A mapped or passthrough field that disappears or changes type is `broken`:
  the refresh fails and the previous revision keeps serving.

### Key rules

* **NIT**: `<name>` is the 9-digit corporate base (`[89]` + 8 digits) when the
  value has no check digit, or has one that verifies with the DIAN modulus-11
  algorithm (`900123456-7`, `9001234567`, `900.123.456-7`, `899999068.00`).
  `<name>_dv` is that check digit, `<name>_form` is `nit`, `nit_dv`,
  `dv_mismatch`, `other_id` or `missing`, and `<name>_digits` keeps the digits
  without a claim. A natural-person document type (cédula, pasaporte, persona
  natural…) is never claimed as a NIT.
* **UNSPSC**: `V1.31162800`, `V131162800` and `31162800` become `31162800`, with
  `_segment`, `_family` and `_class` prefixes; `UNSPECIFIED` is missing. Lists
  become the sorted list of their readable codes.
* **DIVIPOLA**: exact match of the accent-, case- and punctuation-folded label
  against the DANE reference (`releases/native_stack_r1/data/geography/`,
  pinned by digest) plus a reviewed alias list. A municipality is matched
  inside its department; only when the department is missing is a nationally
  unique name accepted. Unmatched labels are NULL and counted.
* **Dates**: Socrata floating timestamps become `DATE`, or a naive `TIMESTAMP`
  holding Bogotá wall-clock time (no DST). Plan month names (`Abril`) become
  the first day of that month in the plan year.
* **Missing values**: `No Definido` (and any token a column declares) is NULL
  and counted as missing, never as invalid.

## Add a new dataset

1. **Write the definition** next to its source package (Socrata:
   `cpdi_source_socrata/secop_tables.py` or a sibling module), classifying every
   field from `https://www.datos.gov.co/api/views/<id>.json`. Choose the row key
   (a natural key the source keeps unique, or `ContentKey`), the refresh
   strategy and a window field with fast grouped counts.
2. **Record a fixture** through the same `$select`:

   ```sh
   python -m ops.runtime.retained_tables record-fixture \
     --table <table_id> --rows 50 --out fixtures/sources/socrata/secop/<table_id>
   ```

   Commit `metadata.json` and `rows.csv`; they bind the definition in tests and
   run through every normaliser.
3. **Check the schema** against live metadata (light requests only):

   ```sh
   python -m ops.runtime.retained_tables check-schema --table <table_id>
   ```

   It exits 0 only when every table is `bound`.
4. **Refresh** into a scratch root on Pegasus under the heavy lock, then read
   the result:

   ```sh
   python -m ops.runtime.retained_tables refresh --root /abs/scratch/tables --table <table_id>
   python -m ops.runtime.retained_tables status --root /abs/scratch/tables --verify
   ```

5. Register the table in `table_definitions()` and add it to the nightly or
   the evening CronJob (a test fails until every table is scheduled once),
   choosing by its measured time; describe its columns where the API exposes
   them.

## Operating

`ops/kubernetes/README.md` documents the two CronJobs: running them by hand,
reading a failed run and rolling a table back to its previous revision.
