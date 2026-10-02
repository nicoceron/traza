# Isolated batch process recovery acceptance

R043/R058 and S15 require completed rows to survive an interrupted worker,
while R056/R075 require explicit retry admission and honest usage receipts.
The normal batch command is the authorized P20 endpoint followed by
`RepeatedWorkService`, shared `OrganizationReads` and P05 transactions.
The signed P21 scheduled-watch path is a separate orchestration boundary;
this test does not enable a sensor or claim continuous monitoring acceptance.

The bounded regression starts a separate local API process over throwaway P05
state and the real parser/cache/service implementations. Only external source
transport uses clearly synthetic official-format OFAC/UN fixtures. Source-cache
and application clocks are injected independently: advancing the source clock
forces a second-row download without expiring the application's active lease.
A kill barrier is emitted only after the second-row raw spool exists, and the
parent independently verifies that the first-row result/usage already committed.

The parent sends SIGKILL to that exact process, reopens the same state, and
reconciles through the normal API. Retrying the original command must not fetch
or bill again; an unexpired running lease must refuse a new execution. After
application-clock lease expiry, a newly confirmed bounded command may reclaim
only the interrupted row. Completed rows, retained evidence hashes and prior
usage remain immutable, and a stale completion must fail. Any later rows remain
pending beyond the confirmed bound. A second SIGKILL run uses explicit cancel and
resume commands, checks their idempotent receipts, and then executes only one
newly admitted row. The interrupted/cancelled usage receipt keeps source calls
unknown and bills zero units; the two completed rows each bill exactly once.

A killed process cannot run `TemporaryDirectory` cleanup. `OrganizationReads`
now uses the same established cleanup owner as `DecisionReads` and
`OpportunityReads`: after acquiring the service's exclusive `fill.lock`, remove
only ordinary `scratch/run-*` directories before a new fill. Cache-only reads do
not sweep. Tests prove a second reader cannot remove an active fill's spool,
symlink targets and unrelated scratch files survive, and immutable retained
projection bytes remain unchanged. No cache row, fill receipt or storage-budget
reservation is rewritten by this cleanup.

The P05 disposable public-cache index conservatively retains the interrupted
fill's byte reservation. This change does not claim automatic storage-budget
reconciliation after repeated process deaths; such a reconciler must account for
all retained objects before releasing a reservation. Existing cooldown and daily
fill caps remain enforced.

This proves local process/SQLite/API behavior using fixture transport. It does
not prove live provider availability, browser export, actual Dagster daemon
restart, production deployment or customer usefulness. No fabricated customer
record is written to live state, and no delivery endpoint is invoked.

Local validation on October 2: both actual-process recovery paths plus API
execution-concurrency and organization-source regressions passed (60 tests).
Ruff, formatting, package boundaries and `git diff --check` also passed.
Run the scoped acceptance with:

```sh
uv run pytest apps/api/tests/test_batch_process_recovery.py \
  apps/api/tests/test_batch_execution_concurrency.py \
  tests/e2e/test_multisource_organization_screening.py \
  --basetemp=artifacts/tmp-batch-recovery -q
```
