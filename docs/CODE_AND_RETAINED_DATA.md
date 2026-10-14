# Code versus retained data

Company-directory acceptance now uses the end-to-end HTTP journey
`uv run python -m scripts.e2e.company_directory --output artifacts/company-directory-e2e`.
Run it on Pegasus inside the serial resource envelope. It starts the real API,
bootstraps isolated authentication/state, reads a private copy of the accepted
retained directory, checks the labeled discovery queries and confirms that the
source bytes remain unchanged. A missing or invalid retained generation fails.
`CPDI_COMPANY_DIRECTORY_TEST_ROOT` may select another accepted generation with
matching labels. The obsolete catalog unit/integration suite was removed under
the owner's end-to-end-only validation policy.

The September 8 checkpoint versions code, tests, contracts, documentation and
small reviewed aggregate outputs. It does not upload the full company directory,
source-foundation inventory, survey search database, raw source downloads or
container images to Git. No existing local or Pegasus files are deleted.

Generated source-foundation and survey-discovery directories are ignored. Their
current local totals are approximately 985 MB and 171 MB respectively. The two
largest generated SQLite indexes are 599,093,248 and 144,572,416 bytes. These
derived artifacts are not raw data, but they still do not belong in source control.
The accepted company directory is separately retained on Pegasus's data volume.

The source builders remain in `releases/native_stack_r1/`. They need their
documented real evidence inputs; they do not manufacture replacement records.
The image packager intentionally consumes the available retained data directory,
so a code-only clone is not by itself a complete data-bearing release. A release
must bind and validate the matching retained artifacts before deployment.

Tests that require retained inventories are distinct from isolated unit tests.
They declare the ignored datasets they read with
`@pytest.mark.retained_data("source-foundation", ...)` (handled by the root
`conftest.py`). Where a named dataset is not installed, as in a code-only clone
and CI, they are reported as skipped with the missing path; wherever it is
installed they run and must pass. A passing suite with local data is not proof
that a code-only checkout includes those inputs, and a skipped retained-data test
is not acceptance. Do not fill missing artifacts with mocked product data or
suppress their absence as a successful release. Clean-checkout artifact
provisioning is a separate acceptance item tracked in the self-service
completion work.

An artifact that tells its readers where other retained files are must use
repository-relative locators (`releases/native_stack_r1/data/...`), which name the
same file in any checkout; an absolute path names a file on the producing machine
only. The SIEP values producer now records its inputs this way. Its
`assignment.json` and `manifest.json` in the current data release were written
earlier and carry the producing Mac's absolute paths, so their readers use only the
`releases/native_stack_r1/data/...` tail of such a path, resolve it inside the
checkout under test and verify the recorded SHA-256. Later evidence pins those
files' bytes, so they are read as they are, not rewritten. Absolute paths that
other artifacts keep only as provenance are never dereferenced.

The accepted company directory is shared runtime state (`/srv/cpdi/state/company-directory`
in a deployment), not part of the data release. Its retained-data tests use the
`company-directory` dataset, a byte-identical copy of the accepted
`directory.sqlite` (and its `acceptance.json`) under
`releases/native_stack_r1/state/company-directory/`. That directory is gitignored
and outside the content-snapshot build inputs, so installing it for tests never
adds the directory to an image. The current copy is the accepted 6cat generation
`a4d5ccb2…cf7bc` (47,349,760 bytes, SHA-256 `ed2aa4e7…cdf0edb`); a different
generation requires relabeling the discovery benchmark rather than loosening it.

The small household/survey published-estimate outputs are versioned because
they contain reviewed aggregate measures and their source provenance, not
respondent records. They do not claim universal DANE or ontology coverage.

## Portable retained-metadata contract

`ops/retained_artifacts.py` is a Python-standard-library, local-files-only
provisioning preflight. `ops/retained-metadata.json` is the small portable file
closure for the current two ignored directories. Its SHA-256 is:

```text
7379cbd47ece9520f3a97b61ce3f758ce393459c13829f4a832cba33c9a972c6
```

The contract contains 379 relative file paths, exact byte lengths and SHA-256
hashes, totaling 1,156,160,253 bytes. It contains no file bodies, machine-specific
absolute paths, credentials or company database. It includes the producer
manifests and both derived SQLite metadata indexes. No blob is added to Git.
The publisher/source review remains separate: exporting arbitrary local files
does not approve their privacy, semantics, freshness, or deployment. Trust the
reviewed contract from the code checkpoint, not a checksum supplied only by an
untrusted transfer directory.

The source and destination `--data-root` layouts have exactly these children
in scope (other sibling directories are untouched):

```text
trusted-data-root/
  source-foundation/...
  survey-discovery/...
```

The source may be an already mounted local directory or an explicit local copy
provided by the operator. This tool does not mount, SSH, download, contact a
publisher, extract archives, query a database, invoke cloud storage, or promote
data. Pegasus transfer remains a separate main-owned operation. Do not point
hydration at a running service's data directory; use a quiescent checkout.

### Verify a checkout before retained-data tests or a build

Run from the repository root; Python 3.12 on macOS/Linux is sufficient, with no
workspace packages required:

```sh
python3 ops/retained_artifacts.py verify \
  --data-root releases/native_stack_r1/data \
  --manifest ops/retained-metadata.json \
  --manifest-sha256 7379cbd47ece9520f3a97b61ce3f758ce393459c13829f4a832cba33c9a972c6
```

A code-only clone must exit 1 with `RETAINED_ROOT_MISSING_RUN_HYDRATE` until
provisioned. Missing or extra files, wrong hashes/sizes, producer artifact-link
mismatches, unsafe paths and nonempty private scratch are failures, never a
successful release or a request to skip tests. Verification checks all manifest
files, not just the indexes. It does not replay the full runtime's semantic
validators; run the existing retained-data tests/runtime preflight afterward.

### Hydrate from an independently trusted local source

`--data-root` must already exist (the tracked small aggregate directory normally
does). Replace the absolute example source path with the approved mounted/local
directory; there is no remote URL option.

```sh
python3 ops/retained_artifacts.py hydrate \
  --source-root /trusted/local/cpdi-data \
  --data-root releases/native_stack_r1/data \
  --manifest ops/retained-metadata.json \
  --manifest-sha256 7379cbd47ece9520f3a97b61ce3f758ce393459c13829f4a832cba33c9a972c6
```

The complete source closure is verified before any destination writes. Correct
existing destination files are verified and left unchanged; incorrect existing
files or extra files refuse the operation. Missing files are created exclusively,
streamed in 1 MiB chunks, hashed during copying, fsynced and then verified again
as a complete closure. There is no overwrite, rename, deletion, automatic retry,
or repair. An interrupted copy may leave partial files/directories; retain them
for inspection. A later attempt rejects wrong existing bytes. Provisioning is
not a multi-file transaction or a concurrent-writer lock.

Only the two exact SQLite index paths are accepted; raw company/RUES stores,
Parquet, spreadsheets, archives, credentials, arbitrary SQLite files, sidecars,
symlinks, hardlinks and nonregular files are outside scope. An empty historical
`source-foundation/gap-profiles/.queue.lock` and empty `.scratch` directories are
explicitly omitted; nonempty versions refuse. These filename/type boundaries
are not a universal secret/PII scan: the reviewed manifest hashes bind the actual
trusted metadata bytes. The limits are 4 GiB total, 4,096 files, bounded directory
depth/entry counts and a manifest smaller than 1,000,000 bytes.

### Export a new reviewed closure after a legitimate metadata update

```sh
python3 ops/retained_artifacts.py export \
  --data-root releases/native_stack_r1/data \
  --output /existing/local/review-directory/new-retained-metadata.json
```

The output must not already exist. Export checks producer `files`/`artifacts`
hash links and component-manifest links, including the gap-verification
producer's foundation-root-relative locators. It records complete current file
membership and detects file mutation during the read. Historical external input
hashes are provenance, not requests to download or fabricate those inputs.
Review a changed closure and update its trusted pin explicitly; do not export a
new manifest merely to hide failed verification. The existing survey builder's
default historical input remains outside a clean clone; hydration is not a
claim that all upstream historical builds can be replayed offline.

### Acceptance boundaries

- Isolated tests: `pytest -q ops/tests/test_retained_artifacts.py --basetemp
  artifacts/tmp/pascal-retained-UNIQUE`. Fixtures exercise filesystem behavior,
  not source correctness or a real product generation.
- Actual local verification: the current 379-file closure was separately
  streamed and checked against the retained metadata, without copying it.
- A clean-clone hydration of the full real bundle and subsequent complete test
  suite are separate operator acceptance steps, not claimed by fixture tests.
- No live company directory, raw lake, application/catalog state, image archive,
  retained private cursor, or secret is provisioned by this contract. No backup,
  deployment, release activation, source acquisition or governance is added.

Implementation uses documented Python [descriptor-relative file operations](https://docs.python.org/3.12/library/os.html)
(`dir_fd`, `O_NOFOLLOW`, `O_EXCL`, `fsync`) and
[streaming SHA-256](https://docs.python.org/3.12/library/hashlib.html). The existing
runtime and image packager remain unchanged; operators must run this preflight
explicitly before their existing build/acceptance workflow.
