# Survey intelligence and shared company discovery

## Successor delivery

The implementation below was subsequently committed and pushed in `8de08c0`.
The general ranked search, cited digital-access brief and coordinated live C2
release are covered in [current delivery](PRODUCT_DELIVERY_2026_09_09.md), including
the memory-only search correction, real-source acceptance and outstanding gaps.
The no-push and runtime statements below describe this earlier implementation
checkpoint, not the current checkout/deployment.

## Historical live result — September 8 Colombia time

RUES is now accepted and searchable on the existing LAN release. Its full
approved source filter was traversed: 2,037,536 rows across 204 pages, with
1,423,728 retained observations and 1,423,727 source candidates in a
1,997,611,008-byte SQLite file (about 1.86 GiB). This is not all RUES, every
Colombian company, or a canonical deduplicated company count. The previous
16,384-candidate SuperSociedades directory remains intact and participates
independently: 1,440,111 combined source candidates.

NEQUI and TRUORA each return one source candidate, matching their independently
researched official corporate NITs. RAPPI's bounded 20-result name page includes
the official operator from both sources; exact NIT returns those two separate
candidates. No hand-inserted aliases or fabricated product records were used.
The live survey check still verifies 571 ANDA studies plus one separately
identified official publication, 5,386 published estimates and 24 studies
matching `videojuegos`. Workbook-derived units, universes and cell provenance
remain explicit; not all listed questions have computed estimates.

The corrected RUES worker finished with exit 0 at 01:11:51 UTC September 9.
Main independently executed the unchanged R2 reader against the closed file:
all 2,037,536 row-ID ledger entries, 204 page/continuation receipts, terminal
HMAC, exact counts, before/after full-file hashes, quick check, foreign keys,
eight actual retained-row reprojections and four name searches passed. Main
then atomically moved only the accepted file with `RENAME_NOREPLACE`, fsynced
the file and both directories, and verified unchanged hashes/inode and all
12 other entries. Subsequent same-root federation, six official-NIT/name API
requests, survey/directory API acceptance and browser checks passed. All five
serving pods retained their prior identities with zero restarts and API ready.

Full normal Python regression: 2,857 passed, nine skipped, one deselected.
Serving API/Dagster/frontend remain on R2; only the isolated loader used the
new r4 image. No Git commit or push was performed by this implementation turn.

### Errors preserved during final acceptance

- The monitor reported `RESOURCE_SAMPLE_INCOMPLETE` and patched suspension
  after the worker had already completed. Job/Pod evidence proves exit 0 before
  that monitoring event; this is not a failed source import. Its generic wrapper
  did not preserve a narrower exception, which must not be invented.
  A separate successor monitor now rechecks exact Job/Pod/container termination
  before an abort patch; main reran 19 offline regression tests successfully.
  It is prepared for future supervised runs, not installed as a daemon or run
  against this completed job. Historical frozen operator receipts are unchanged.
  The remaining read-to-patch race is not claimed eliminated. See
  `artifacts/live-only-20260908/rues-monitor-terminal-successor.py` and the
  [documented Job termination conditions](https://kubernetes.io/docs/concepts/workloads/controllers/job/#terminal-job-conditions).
- The first promotion **check** refused before rename because the main JavaScript
  serialization rounded a nanosecond timestamp beyond its exact integer range.
  Correcting the lossless JSON integer made the check pass; no data was changed
  to bypass the check, and there was no uncertain-rename retry.
- The first post-promotion diagnostic returned `SQLITE_READ_INCOMPLETE` under its
  ten-second scan budget. A separate helper retained all checks and added safe
  statement diagnostics with 30-second / 180-second scan/process budgets; it
  passed. The original failure did not identify its statement or exact SQLite
  error, so its cause is not asserted more narrowly. Production query deadlines
  were not relaxed.
- The source-quality ledger excludes 609,580 missing/invalid scoped NITs,
  4,225 invalid check digits and three unusable names. No replacement values
  were invented. Unreviewed legal-form categories remain outside this filter.

Primary receipts: `artifacts/releases/rues-seek-worker-r4-20260908/snapshot-r4/`
(`worker-completion.json`, `candidate-closed-file-evidence.json`,
`main-old-reader-result.json`, `main-promotion-result.json`,
`main-same-root-final-result.json`, `main-official-brand-crosscheck.json`,
`main-live-survey-directory-result.json`, and
`post-promotion-preservation-20260909T012147Z.json`).

### Remaining boundaries

Universal source semantics/units/grain/safe joins remain unfinished:
`first_layer_complete=false`. DANE REE export and `qmzu-gj57` remain explicit
directory gaps. Brand-token matching is not a general alias/identity resolver;
many RUES candidates have no Supersociedades financial observations. Broad-prefix
concurrent search load is not production-tested. SSO/customer onboarding, wider
screening lists and full production approval are not delivered by this release.
This current result supersedes the pending statuses in the chronological log below.

## Acceptance scope

Replace repeated company-name source queries with a retained, provenance-bearing
directory. Expand DANE beyond the existing territorial backbone through searchable
survey questions and verified published estimates. Never use three-row samples as
population estimates or equate an unpromoted company observation with a canonical
identity.

## Work order

1. Correct nested ANDA source titles and append the newly discovered study 914.
2. Build a deterministic study/module/variable discovery index from the complete
   available inventory. Preserve missing codebooks, access failures and unapproved
   meanings explicitly.
3. Retain company names and validated identifiers with source revisions in SQLite.
   Refresh in bounded, checkpointed jobs, preserving the last verified generation.
   Search locally by exact identifier and name tokens, not arbitrary substrings.
4. Parse official published survey estimates with source hashes, exact locators,
   periods, units, populations and geographic domains. Add consumer/cultural,
   time-use, household, tourism and microbusiness measures where verified.
5. Serve and display these through authenticated, bounded read APIs. Keep source
   observations distinct from approved entities and restrictive-list name matches.
6. Validate source artifacts, API contracts, UI and cluster resource limits before
   freezing a single coordinated content-snapshot release and verifying it live.

## Shared read interfaces

- `GET /v1/organizations/discover?query=&limit=20`: local retained directory;
  source coverage and freshness accompany candidates. No external fetch on typing.
- `GET /v1/surveys?query=&family=&limit=20&offset=0`: study summaries, with search
  across available question/variable descriptions and pagination.
- `GET /v1/surveys/{study_id}?query=&limit=100&offset=0`: study context and bounded
  variable metadata. Source labels remain source assertions, not semantic approval.
- `GET /v1/surveys/{study_id}/indicators?query=&limit=100&offset=0`: verified published
  aggregates. Unmaterialized studies return an explicit status, not invented rows.

Survey discovery returns `version=survey-discovery/1`, `registry_revision`, `items`,
`total`, `offset`, `limit`, and `families`. Detail replaces items with `study` and
`variables`. Indicators return `version=survey-indicators/1`, `study_id`, `items`,
pagination, `status` and `limitations`.

An indicator carries stable `indicator_id`, `study_id`, `family`, `label`, `period`,
`geography` (level/code/label), `population`, `unit`, `value`, `source_url`,
`source_sha256`, `source_locator`, and explicit uncertainty/limitations. Never
distribute a regional estimate to municipalities or link anonymous respondents
between studies or to compliance identities.

ANDA study IDs remain decimal. Verified official publications with no matching
ANDA record use a distinct `publication-<24 hexadecimal digits>` identity,
`record_type=official_publication`, and their official DANE URL. Their presence
does not increment the ANDA-study count or imply a discovered microdata codebook.

## Additive package surfaces

`cpdi_catalog_state.company_directory.CompanyDirectoryStore` owns the separate
retained directory SQLite file under `/srv/cpdi/state/company-directory/`, atomic
snapshot replacement, local FTS lookup and internal single-candidate resolution.
It does not mutate `catalog.sqlite` or `app.sqlite`. P22 supplies its configured
path and runs bounded refresh jobs, never on request or API startup.

`cpdi_source_socrata.company_directory` exposes deterministic source schema,
query, identifier and projection validation to that refresh job. It performs no
network or state writes. `cpdi_source_socrata.agricultural_semantics` is the
existing pure EVA projection contract used by the integrated semantic builder.

`cpdi_source_web.survey_indicators` is the pure published-annex projection surface.
P25's explicit builder obtains its inputs through P07; public API reads never
download or parse raw workbooks. The static metadata index follows the existing
P22 immutable ontology-reader pattern, not a second writable catalog authority.

The public-module lists document these bounded integration surfaces. No frozen
R1 DTO, migration or endpoint is replaced. New API reads are additive in the
current route registry; all retain `entity:read` and closed query allowlists.

## Completion evidence

Implementation, source validation and live deployment are separate checks. This
document is a working plan, not a claim that all national data or all survey
semantics are complete. Blocked source exports and unresolved designs remain
specific gaps; no mocked production data, blanket ontology approval or invented
brand-to-NIT aliases are permitted.

## Real source scope in this release candidate

The survey reader loads 571 ANDA study records and one separately identified
official EGIT publication. It exposes 5,386 published estimates: 5,330 from ECC,
ENUT and ENLEC, plus 56 selected household, expenditure, technology, tourism,
microbusiness and multipurpose-survey estimates. These are not respondent rows
or complete semantic coverage of 571 studies. The discovery inventory contains
99,329 metadata definitions, not 99,329 independently approved analytical fields.

The ENUT duration projection converts published hh:mm to minutes per participant
per day; it must not be relabeled as a population mean. Household projections
preserve conditional universes, historical nominal periods and geographic scope.
EGIT 2026-Q1 has a publication identity, never an invented ANDA study ID. Search
with no matching estimates is distinct from a study not yet materialized.

The verified local 6cat directory generation scans 40,000 publication rows,
retains 39,949 observations and contains 16,384 literal name/NIT candidates
covering 13,971 distinct NIT bases. Its SQLite file is 47,349,760 bytes. This is
the largest-companies publication, not Colombia's universal business registry.

The separate RUES source c82u-588k uses an explicit reviewed corporate-form and
registration-category filter. Its preflight count is 2,037,536 registration rows.
The first 5,000 selected rows consumed 2,201,908 HTTP body bytes, giving a rough
897,293,364-byte full-scan estimate, not a guaranteed final size. In that page,
4,753 NITs were absent/empty; this ordered sample is not an estimate of missing
identifiers across the whole publication. Missing identifiers and invalid check
digits remain exclusion receipts, not inferred company identities.

RUES refresh is an explicit one-shot operator job. It does not run while typing
or at API startup. It has sequential 5,000-row pages, bounded retries, a one-hour
deadline, 512 MiB RAM / 500m CPU job limits, a 1 GiB consumed-HTTP-body cap and
an 8 GiB visible old/staging/index/journal disk budget. This is an application
guard, not a filesystem quota: open-unlinked SQLite spill also requires operator
monitoring during the accepted job. A failed generation cannot replace
the last accepted one. The separate daily 6cat template starts suspended; an
unapplied template is not a running refresh schedule.

## Live LAN release acceptance

Content-snapshot release `sha-5d6996200e35a63cd44f637d278c944c3f93ef08`
is deployed on the existing cluster. All five deployments have verified runtime
configuration digests, unchanged resource limits and healthy replicas. The
frontend stays on Thinker; API, retained storage and Dagster stay on Pegasus.
The retained evidence was promoted from the existing data authority without a
fresh bulk catalog download. This snapshot is not a Git commit.

Receipts under `artifacts/releases/survey-directory-r2-20260908/` include:

- `snapshot-r2/rollout-cluster-verification.json`: actual image configuration,
  resource, placement and health checks.
- `live-product-acceptance.json`: real DISTRACOM lookup and independent OFAC/UN
  read/reuse checks. Neither result is a clearance; no synthetic case was made.
- `live-survey-directory-6cat-acceptance.json`: authenticated live survey paging,
  ten published-estimate groups totaling 5,386 rows, and real directory queries.
- `browser-survey-acceptance.json`: actual browser survey search, cultural
  estimates, source questions, periods, populations and geographical scope.
- `snapshot-r2/company-directory-6cat-completion.json`: real Pegasus import,
  40,000 source rows, 39,949 observations, 16,384 candidates, 51 exclusions.

For a concrete journey, open **Territorio y mercado → Explorar encuestas**,
search `videojuegos`, select **Encuesta de Consumo Cultural - ECC - 2020**, and
search its estimates and variables. The live index finds 24 studies; that ECC
edition exposes 136 topic-matching estimates and 11 question occurrences across
source modules. Topic matches can include related rows from the same published
table; these are not 136 independent measures of video-game use.

The 6cat-only live search returns RAPPI=2 and DISTRACOM=1 candidates, NEQUI=0 and
TRUORA=0. RUES acceptance is separate and pending its supervised full import;
the UI must not claim that source is loaded before atomic generation acceptance.

Validation: the final full Python suite passed 2,798 tests (19 skipped, one
deselected); the separate operator suite passed 231 (three skipped, one
deselected); frontend checks passed 136 tests, type checking and build. These
tests supplement, not replace, the live receipts above.

This remains LAN-pilot approval, not universal data coverage or production
certification. Source foundation accounting is 121,714 source objects and 22,120
current inventory records, not 121,714 datasets; `first_layer_complete=false`.
Study metadata, validated published estimates and safe join contracts remain
different levels of evidence. Unfixed publisher-disputed libpng security findings,
human acceptance, source governance and recovery remain separately recorded
gates. No raw workbooks, company-directory SQLite files or bulk data archives
belong in Git.

## RUES worker follow-up: full import still under acceptance

The first offset traversal was stopped with its partial checkpoint preserved.
The first keyset worker then stopped before reading source rows because it
required the entire metadata response to retain a historical byte hash. A fresh
response had a different byte hash, while the explicitly reviewed source ID,
publisher, terms, 36 field types and source timestamps retained the exact reviewed
revision. The exact differing metadata field was not established.

Worker r2 (`sha-9c059307f09f6dc1e8529448069047d33b264867`) therefore validates the
independently pinned reviewed-field revision at both ends of acquisition and
retains each actual metadata response hash separately. This does not approve
unreviewed metadata or weaken the corporate filter, identifier validation,
unique-row traversal, terminal-page or exact-count checks. Its full normal Python
regression passed 2,842 tests, with nine skipped and one deselected; this is not
full source-generation acceptance.

This worker does not replace the serving API or frontend. Its candidate occupies
a new isolated directory on Pegasus; both prior attempts and the live 6cat
directory remain preserved. Promotion requires actual complete-source evidence,
an independent read through the unchanged serving release, fresh writer checks
and an atomic no-replace move. Import and release receipts are retained under
`artifacts/releases/rues-seek-worker-r2-20260908/`.

Worker r2 passed its live image/contract/resource preflight and started a real
full-source traversal. Main subsequently stopped it explicitly because sustained
observed throughput projected beyond the unchanged one-hour cap. Its exact Job
is suspended and its pods terminated; staging is preserved and no generation
was promoted. This was a controlled operator stop, not a source error or a
completed directory. `snapshot-r2/main-directed-stop.json` records the boundary.
The next proposed optimization is a separately validated RUES-only 10,000-row
page size; 6cat's page size, source classification and total resource caps remain
unchanged. No full-generation speed or memory claim follows from request-count
arithmetic alone.

### RUES r3: reviewed 10,000-row traversal

The bounded live comparison completed against the real source: early and late
10,000-row pages exactly matched the ordered literal records and projected
observations from two 5,000-row pages. Eleven requests returned 40,001 comparison
rows and consumed 18,162,813 HTTP bytes in 59.90 seconds. Both count reads were
2,037,536 and both reviewed metadata revisions agreed. These are comparison
rows, not a completed directory or 40,001 unique companies. The probe's roughly
122 MiB peak process RSS is not proof of the new full worker's peak memory.

Worker r3 is frozen as content snapshot
`sha-1214ccb497888e30523b46af9d2ea113fd5a39bf` (not a Git commit). Only RUES moves
to 10,000-row pages and a 10 MB data-response bound; 6cat retains its existing
limits. Total acquisition, RAM, CPU and elapsed-time caps remain unchanged.
The full normal Python regression passed 2,844 tests, with nine skipped and one
deselected. The built worker's fresh scan has zero critical and zero fixable high
findings; the existing unfixed, publisher-disputed libpng finding remains a
recorded bounded-LAN-worker exception, not production security approval.

The new candidate root is `state/company-directory-seek-r3-candidate` on Pegasus.
The accepted 6cat directory and all three prior RUES attempts stay intact. The
serving API, Dagster and frontend remain on their existing R2 images. Real full
generation, unchanged serving-reader validation and atomic promotion are still
required; the build and bounded probe alone do not enable RUES in search.
Evidence: `artifacts/releases/rues-seek-worker-r3-20260908/` and
`artifacts/live-only-20260908/rues-10k-preflight.json`.

The r3 worker subsequently terminated with `DIRECTORY_ROW_TYPES` after its last
successful checkpoint of 810,000 rows (81 pages). This was an application
validation error, not an OOM or a successful generation. Its normal exception
cleanup removed the temporary r3 staging directory; the checkpoint, failure
status and all prior attempts remain, and no RUES database was promoted.

The user then authorized using Pegasus's available capacity, superseding the
small-server resource profile. A documented in-place resize patch was accepted
at 00:00:00 UTC September 9, but the source worker had already exited at 23:59:49
UTC. The patch did not increase that process's effective resources and did not
cause its earlier failure. The next-worker template now starts at 2 CPUs and
2 GiB, with further increases allowed when needed; see
[Pegasus resource policy](PEGASUS_RESOURCE_POLICY.md). The source-data parser
failure requires a separate evidence-based fix, not a memory increase alone.

A bounded diagnostic of the next source window found one 58-character
`razon_social` value containing a Unicode control character, with otherwise valid
NIT/DV. Source counts and reviewed revision matched before and after the probe;
it does not prove byte identity with the discarded failed response. The parser
now counts unusable name literals under the existing `unusable_source_name`
exclusion, retaining every source row ID for traversal accounting. It neither
strips the character nor invents a replacement name. Valid literal identities
and all other field/classification checks are unchanged. Focused regression:
212 passed, three skipped and one deselected; full-generation acceptance remains
pending the corrected worker.

The corrected r4 content snapshot is
`sha-5303071a985e699af0783960bb01a9206083c3a1`; actual image configuration is
`sha256:299768dc531c8ce83a29dfef1a0305d22366c938e23dc5d2a241c1407b4279df`.
Its full regression passed 2,857 tests (nine skipped, one deselected). Pegasus
import and the real no-fetch preflight passed. The full worker started at
00:28:58 UTC September 9 with observed 2-CPU and 2-GiB container limits, preserving
all prior attempt directories. These are actual larger runtime limits, unlike
the ineffective patch after r3 had already exited. The candidate is isolated
under `state/company-directory-seek-r4-candidate`; final generation and promotion
acceptance are still pending. Receipts are under
`artifacts/releases/rues-seek-worker-r4-20260908/`.
