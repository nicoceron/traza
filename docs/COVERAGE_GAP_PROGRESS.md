# Coverage-gap implementation: first slice

Follow-on company lookup, OFAC, tenant cases and full ontology review queue:
[measured implementation and remaining work](COMPANY_CASE_ONTOLOGY_SLICE.md).
The later slice is branch-only; the original results below are not evidence
that these newer components were deployed.

2026-09-05 · `codex/coverage-gap-resolution`, based on merged main
`fbc4e2bc16350498b292730dafeab259ee3e093c`.

Status: implemented and source-service verified on this branch. Not merged back
to main or deployed by this slice. The existing live pilot is unchanged.

The following measurements belong to the first slice. Subsequent guided-brief
composition and its isolated browser checks are documented separately in
[`GUIDED_DECISION_BRIEFS.md`](GUIDED_DECISION_BRIEFS.md). The full product delivery
sequence is in [`product/FINAL_PRODUCT_PLAN.md`](product/FINAL_PRODUCT_PLAN.md); neither source tests nor
browser replays make those broader workflows complete.

## What this adds

1. Two useful procurement views: how the State buys (method) and which buyer
   sectors contract. These are new projections of the existing SECOP II source,
   not two additional datasets. Five reviewed recipes now span three sources.
2. A second-department selector, side-by-side source groups and four DANE
   contextual fields. Only the selected recipes/territories are loaded. The
   second read is sequential and reuses the existing bounded cache.
3. Strict serving contracts and consumer parsing. Wrong units/source, unexpected
   aggregate fields, duplicated grains and receipt/row mismatches are rejected.
   The current OpenAPI describes the extension; frozen R1 remains untouched.
4. Explicit missing-year coverage, not merely a count of available metric
   groups. A two-year DANE projection now has its own reproducible hash and
   retains the hash/ID of the source time series it came from.
5. A combined JSON export preserving both result sets, independent source
   capture times, unmatched groups, units, caveats and DANE/source provenance.

It does not convert names into identities, buyer-sector labels into CIIU,
registration cohorts into demand, contracts into supplier revenue, or direct
procurement into a corruption finding. Catalog discovery remains optional
support for these actual execution workflows.

## Measured acceptance

The full offline Python suite passed 1,958 tests (one deselected). The separate
Kubernetes/image-preflight checks passed 22 tests; the web build, TypeScript,
19 Node tests and 51 Vitest tests passed. Ruff and package boundaries passed.
These do not replace deployed/browser acceptance or a fresh vulnerability scan.
The build still warns about the existing lazy chart/map chunks above 500 KiB.

All five recipes fetched successfully for Antioquia, 2023–2024: 346 aggregate
groups and 60,755 response bytes. The two new procurement views fetched for
Atlántico: 58 groups and 7,526 bytes. Total: seven selected reads, 404 groups,
68,281 aggregate response bytes. Repeats reused identical run IDs/evidence and
left zero scratch files. Their shared retained directory was 285,094 bytes,
about 278 KiB; this is disk for these reads, not RAM or a whole-product estimate.

The real pinned DANE profile covers both 2023 and 2024 for GDP, population and
poverty in both departments. It passes the new serving contract with distinct
projection/source hashes. Missing-year handling is tested with controlled
incomplete input; it is not asserted as a gap in these two live profiles.

All seven actual serialized results passed the web Zod parser in a cache-only
wire replay. For 2024, the two-territory functions found 11 comparable method
groups and 16 comparable buyer-sector groups, with two and five unmatched groups
respectively. Four contextual DANE fields had a same-year value on both sides.
These are comparisons of observations, not causal or investment conclusions.

Secret-free counts/hashes and the failed buyer-level probe are retained in
[`decision-gap-source-verification-2026-09-05.json`](../releases/native_stack_r1/decision-gap-source-verification-2026-09-05.json).
Raw aggregate bodies, caches and scratch paths remain ignored under `artifacts/`.
No full dataset materialization, new daemon, paid service or backup was added.

Reproduce the bounded source-service checks from the app checkout:

```sh
uv run python -m releases.native_stack_r1.verify_decision_gap_reads \
  --state-dir artifacts/coverage-gap-20260905/live-state \
  --output artifacts/coverage-gap-20260905/antioquia-context-receipt.json \
  --department 05 --year 2024 \
  --dane-backbone releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz

uv run python -m releases.native_stack_r1.verify_decision_gap_reads \
  --state-dir artifacts/coverage-gap-20260905/live-state \
  --output artifacts/coverage-gap-20260905/atlantico-context-receipt.json \
  --department 08 --year 2024 \
  --recipe procurement-methods --recipe procurement-sectors \
  --dane-backbone releases/native_stack_r1/data/dane-decision-backbone-2026-09-04.json.gz
```

These commands may fetch again after cache expiry, subject to the same bounds.
The DANE option reads the pinned backbone, not every remote DANE endpoint. This
verifier does not stand up an authenticated HTTP server or test the deployed UI.

## Remaining gates and gaps

- Coordinated API/Dagster and web/BFF promotion, followed by the current
  `ops/kubernetes/verify_decision_reads.py` and browser export/cancellation,
  partial-source and responsive checks. A v3 web consumer rejects old v2 data;
  do not deploy only the frontend. Follow the existing activation runbooks.
- The exploratory SECOP buyer-identity aggregate timed out at 25.002 seconds
  with zero bytes. It was not made into a released recipe or hidden behind an
  unbounded retry. Buyer-level concentration needs a proven bounded source plan.
- Department/year combinations beyond the seven measured reads remain untested
  live. Catalog presence is not operational coverage for every combination.
- The earlier inventory's 6,036 unknown-domain IDs, 150 partial and 10 blocked
  historical profiles remain a semantic-review queue; this slice did not
  re-audit or resolve them. The 108 individual and 20 combined opportunities are
  still hypotheses to validate, not delivered features.
- Tenant-isolated batch screening, reviewed identity/relationship promotion,
  generic document/agent/metric/report services and production acceptance remain
  outside this slice. Previously recorded security/governance/recovery gates
  are not waived by passing these tests.

Contract, ownership, versioning and official documentation used:
[`decision-reads-v3.md`](../agent_tasks/contract_changes/P20/decision-reads-v3.md).
