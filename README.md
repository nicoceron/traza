# Colombian public-data audit tools archive

This branch is a source-only snapshot of the reusable audit tooling that remained
on the retired local `main` branch at commit `82f50e9`. The active CPDI product is
developed on `codex/native-stack-r1`; this archive is not a deployable application
and must not be used as a second runtime implementation.

Included:

- public-source discovery and extraction scripts;
- evidence-catalog and Pilot ontology builders;
- normalization, duplicate-review, materialization, and validation contracts;
- deterministic unit tests and operator documentation.

Intentionally excluded:

- downloaded JSONL/GZIP corpora and source samples;
- DuckDB, SQLite, Parquet, GeoParquet, screenshots, checkpoints, and generated
  outputs;
- caches, virtual environments, credentials, and the retired branch history.

The exclusion is deliberate: the retired tree contains multi-gigabyte generated
artifacts, including individual files larger than GitHub's normal blob limit.
Those artifacts remain local and reproducible from the source manifests; they are
not source code.

Run the source-only test suite with an ephemeral environment:

```sh
PYTHONPATH=. uv run --no-project \
  --with pytest \
  --with duckdb==1.5.5 \
  --with pyarrow==22.0.0 \
  pytest -p no:cacheprovider evidence_catalog/tests pilot/tests -q
```

The connector scripts perform real network requests when executed. Review each
script's arguments and source terms before running it; credentials must be supplied
only through its documented runtime environment and must never be committed.
