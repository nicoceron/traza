# Search, decision products and retained-data delivery

Work started September 8 in Bogotá; verification receipts use September 9 UTC.

## Checkpoint and product scope

The previously accumulated implementation was committed and pushed as
`8de08c003b5d4f79c8a01e4582273dd134e96331` on
`codex/coverage-gap-resolution`. It contains code, tests, contracts, documentation
and small evidence-bound aggregate releases, not the raw corpus or generated
SQLite indexes. The checkpoint's staged payload was 252 files / 5,094,111 bytes.
No file exceeded 1 MiB. Three staged secret-scanner findings were independently
inspected: all were public image-reference commit hashes in historical deployment
manifests, not credentials. Separate recursive scans of the three selected small
aggregate releases reported no findings.

The reference products combine name matching, source-specific screening,
monitoring, statistical analysis, public-source retrieval and reports. Their
published feature lists are comparisons, not evidence of access to their data
or permission to reproduce their commercial coverage:
[Compliance](https://www.compliance.com.co/),
[Álgebra](https://algebra.com.co/), [DatosCol](https://datoscol.co/es).

## Additive implementation after the checkpoint

- **General company retrieval:** existing SQLite FTS5 indexes; exact NIT and
  normalized-name matches first, then token-aware ranking. Evaluation pools are
  bounded. One-edit spelling suggestions are separate, evidence-bearing results,
  not identity confirmations, probabilities or canonical merges. No brand alias
  list and no directory rebuild/full redownload.
- **Source failures:** a failed directory source does not erase successful
  source results or become an empty result. The response and UI show partial
  coverage; total failure remains an error. Counts describe successful sources.
- **Selection:** the UI no longer opens the first promoted organization
  automatically. Users choose the subject; selecting a spelling suggestion
  performs a new exact-text search, not an automatic identity decision.
- **Decision output:** `GET /v1/survey-briefs` and an explicit market-page action
  serve twelve reviewed ECV/ENTIC published cells in separate question sections.
  Original period, population, unit, uncertainty, annex/cell and source hashes
  accompany each value. An exported JSON brief is not a server-saved case.
- **Portable retained metadata:** the 379-file, 1,156,160,253-byte external
  closure has a small reviewed path/hash manifest. Verify/hydrate commands
  accept only an approved local source, never overwrite existing files, and
  refuse missing or altered inputs. These are generated metadata/indexes,
  not 1.16 GB of company records. See [provisioning](CODE_AND_RETAINED_DATA.md).

The directory is an identity-retrieval layer. Screening providers and their
matching policies remain separate. Successful directory retrieval does not
prove sanctions clearance, beneficial ownership or current legal standing.
The ten-family [underused-data matrix](UNDERUSED_DATA_PRODUCT_MATRIX.md)
distinguishes executable published aggregates from further interpretation work.

## Architecture and API availability

Shared company-name/NIT indexes, frequently reused official aggregate releases
and source-specific screening publications are retained once on Pegasus.
Bounded recipes retrieve relevant source partitions when necessary, reuse
versioned results and remove scratch data. Source evidence is retained for
reproducibility. A government API working today is not a latency guarantee,
an immutable snapshot or permission to make unsupported joins.

The live node check during this work found approximately 5.6 GiB available RAM
and 257 GiB free disk on Pegasus. The user has authorized its available CPU,
RAM and SSD; no new purchase or backup/governance work is introduced here.

## Remaining work, not silently waived

- Universal source semantics are **not complete**. The current foundation
  manifest accounts for 121,714 source objects, not that many datasets.
  Its whole-resource approval counter remains zero: scoped reviewed projections
  do not establish every field, revision, universe or join of an entire source.
  This does not mean the scoped DANE/SECOP/company/screening products are unusable.
- Broader screening (PEP, judicial/disciplinary/fiscal records, adverse media,
  beneficial ownership) needs source access, terms, matching and evidence review;
  it is not delivered by adding fuzzy company-directory search.
- Generic document search, model agent, generic metric execution and report
  drafts are gated separately. Existing disabled gates must not simply be flipped.
  Durable private reports need actual case permissions, supported templates,
  verified evidence, sensor execution and persisted download/restart acceptance.
- Historical ENPH/cultural cells are useful context, not current demand. Broader
  financial ratios and unsafe SECOP process/supplier joins remain blocked by
  source-specific semantics; test-marked SIEP values are not product statistics.
- Customer onboarding/roles, batch monitoring, customer journey acceptance and
  production operations are distinct from an internal LAN release. Deferred
  backups, public-domain setup and governance are not marked passed.

## Verification status

The initial implementation checkpoint is pushed. Post-checkpoint code and live
rollout acceptance are recorded separately; a passing local suite is not a
deployed release. Frontend build, 115 Vitest tests, 26 Node tests and TypeScript
passed in the local retained-data workspace. Focused API tests use real
retained published aggregates; deliberately corrupted in-memory payloads are
isolated rejection tests and never enter product storage.

The first brief-route test expected method rejection but received the existing
media-type guard (415) for a body-less POST. It now sends a valid JSON body and
verifies the intended 405; no production guard was weakened. Large ECharts and
MapLibre bundle warnings remain visible; this change does not claim to fix them.
