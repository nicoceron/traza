# Traza public search verification · 14 December 2026

[Attempt ledger](2026-12-14-fresh-searches.csv) · [Summary and exclusions](2026-12-14-fresh-searches.json) · [Browser journey](../../../scripts/e2e/fresh-searches.mjs) · [Phrases](../../../scripts/e2e/fresh-searches.txt)

## Result

600 distinct Spanish phrases produced 600 fresh, verified first pages on
[the live search form](https://traza.nicocerond.workers.dev/customers).
The run covered 2025 nationwide goods searches with 200 each for processes,
contracts and plans. It ran from 05:08:25 to 05:57:03 UTC, including pauses,
browser changes and retries. The 48 minutes 38 seconds measure wall time.
This exercise used at most four simultaneous visitors.

Of the final 600 phrases, 576 succeeded on the first attempt. The other 24
hit the 45-second deadline and succeeded once each on retry. The CSV retains
all 624 attempts for these phrases. Four additional phrases reached the
server but lost browser confirmation during an interruption or click timeout.
Those four were excluded and replaced with new phrases in the same stages.
The JSON names the exclusions and replacements. The production attempt ledger
rose from 74 to 678 successes, consistent with the 600 verified results and
four exclusions. It also recorded 24 cancellations. An earlier upstream failure
was present before the run.

| Stage | Fresh | Nonempty | Empty | Displayed rows | Timeouts | Median response | p95 response |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Processes | 200 | 200 | 0 | 3,946 | 4 | 2.83 s | 12.84 s |
| Contracts | 200 | 200 | 0 | 3,802 | 7 | 3.03 s | 17.44 s |
| Plans | 200 | 120 | 80 | 2,356 | 13 | 3.73 s | 18.45 s |
| **Total** | **600** | **520** | **80** | **10,104** | **24** | **3.19 s** | **17.44 s** |

The table uses successful attempts only. The first-attempt p95 including
timeouts was 32.32 seconds. The p95 across all 624 attempts was 29.77 seconds.
Response timing starts just before clicking submit and ends when the browser
reads the JSON. Full successful browser verification including selection or
empty-state checks took 3.32 seconds at the median and 21.03 seconds at p95.
Percentiles use nearest rank. Rows are page observations and can overlap.
There were 520 distinct nonempty normalized projections. Every empty page
was independently fetched and verified.

## What was verified

The browser checked the requested phrase, stage, year, dataset, sort, no-store
header, fresh cache state, observation time, count and visible interface. Each
nonempty result had to match the first record ID and enable the selected CSV
control. Every empty search had to display the explicit no-observations state.

The live evidence store was read only for the matching fixture snapshots.
Reconciliation checked 600 distinct query hashes, snapshot IDs and receipt
hashes. All 1,800 timestamped source responses were HTTP 200 in the expected
order of metadata, projection, metadata. Both metadata reads agreed on the
dataset revision. Raw body and normalized projection hashes were checked
separately because the source may include an overflow row. The CSV stores
timestamps and digests without publishing source bodies. Its SHA-256 is in
the JSON. No Traza result cache was reused or cleared. Traza cannot establish
how the government publisher caches requests inside its own infrastructure.

## Operating conditions

The live API ran on Thinker with Pegasus prepared. Both hosts used
`traza:fresh-3` with image digest
`sha256:04ef31d033f9f003565ee744209eb3d6743618a8fec400636d82d198c634b9f9`.
The Worker remained on `b4cca07d-721a-4ae1-b582-84a87793f7b2`.
The first 39 attempts used four Chrome sessions on the Mac. Ten timed out.
The rest used two sessions, then one for the last retry. Chromium on Thinker
completed the last 299 successful searches through the public Worker after
the Mac became overloaded. Browser groups differ in network path, client
load, phrases and timing. Their speeds cannot establish a causal improvement
or a customer service guarantee.

The API pools connections and paces source traffic across searches. Each
fresh search has its own evidence workspace and three source reads.
After the run, both hosts agreed on the active writer and prepared standby.
The remote checkpoint validated, the scanner and job sensors were healthy,
and a fresh browser reached Google sign-in. The sign-in control appeared in
1.25 seconds in that check. A separate screening check during the planned
switch initially returned unavailable before its data refresh finished.
It passed after refresh with 10,146 organizations and 11,381 aliases.
