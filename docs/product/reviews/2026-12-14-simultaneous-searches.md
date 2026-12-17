# 600 simultaneous SECOP searches · 14 December 2026

[Browser journey](../../../scripts/e2e/simultaneous-searches.mjs) · [Phrases](../../../scripts/e2e/fresh-searches.txt) (raw per-search CSV/JSON evidence stays outside Git)

## What the browser saw

| First page | Verified | Median | p95 | Slowest | Rows | Empty pages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fresh government search | 600 | 13m 52s | 30m 14s | 32m 17s | 10,104 | 80 |
| Dated national index | 600 | 4.18s | 6.85s | 7.11s | 5,116 | 80 |

These are separate synchronized bursts against isolated application stacks
on Thinker, using real databases and the published national records. Each
used the same 600 distinct phrases for 2025, split evenly among contracts,
processes and plans. Two machines ran the live test and the Mac ran the index
test. Each had 600 anonymous Chromium tabs in 12 browser contexts. The clocks
recorded a click spread of 801 ms and 24 ms respectively. The final click
preceded the first completed response by 3,449 ms and 1,300 ms respectively.

Timers start on click with the form already loaded. The table includes the
wait for the rendered list and browser assertions. Live checks also select a
record and verify the CSV control where results exist. A 202 ticket does
not count as a result. Percentiles use nearest rank. The host also ran index
construction during testing. The tests establish a single burst through the
application origin. Distribution across customer networks, Cloudflare transit,
authenticated workspaces and sustained throughput remain unmeasured here.

## Fresh source results

The first click was at 01:25:29.897 UTC on 15 December. Wall time through
the final UI verification was 1,937.426 seconds. The first two calls entered
immediately and the other 598 waited. Five source timeouts each recovered
on one automatic retry, leaving 595 first-attempt successes. Each successful
response reported `fetched`. All 600 query and snapshot identifiers were
distinct. The receipt audit checked each saved query, the snapshot and raw
and normalized projection hashes, the ordered metadata–projection–metadata
triplet and matching source revisions. The successful triplets contained
1,800 HTTP 200 responses and 38,570,496 bytes. Empty results can legitimately
have identical projection hashes. The sample counts are page observations.

## Indexed results

Each phrase executed a new literal lookup on a verified five-field copy,
with no saved query response. The 2025 files cover 1,017,007 contracts,
1,531,370 plans and 1,855,669 processes. The dated preview shows up to ten
rows in source order. The fresh page can show twenty and supports evidence.
All 80 empty pages were plans and agreed across both modes. Matching empty
states do not establish identical ranking, coverage or freshness.

In two 200-tab contracts runs the preview p95 went from 15.20 to 5.41
seconds after worker-local read connection reuse. Both returned 1,949 rows.
Host load varied. Each permission and capability decision still comes from
a new read transaction. A separate [queue journey](../../../scripts/e2e/queued-search.mjs)
checked cancellation, viewing an interim preview while queued and the
transition to the final result.

## One Chromium context per user

The additional profile trials ran on the same 2025 index and used the same
600 phrases. Every completed burst independently checked the term, scope,
revision, index timestamp, dataset, displayed row count, exact description
match, buyer, record identifier and empty states. Each response was a fresh
no-store index lookup. All clicked before the first result arrived.

| Browser placement and code loading | Start spread | Median | p95 | Maximum | Verified |
| --- | ---: | ---: | ---: | ---: | ---: |
| 450 Mac, 150 Thinker, on click | 222 ms | 16.64 s | 28.15 s | 28.38 s | 600 |
| 450 Mac, 150 Thinker, on page load | 315 ms | 10.51 s | 21.13 s | 21.25 s | 600 |
| 600 on Mac, on page load | 149 ms | 4.33 s | 6.83 s | 7.18 s | 600 |

The last run used 600 independent Chromium contexts with one tab each
against the same server. All 600 requests overlapped. The final click
preceded the first response by 1,268 ms. Wall time was 7.241 s and there
were no retries. This is the closest of these trials to a dedicated
application server with an external load generator. Preloading shifts
script work to initial navigation. The faster final trial also freed
the origin from running browsers. The measurements do not isolate
the effect of any single change.

An earlier isolated-profile attempt failed on 322 of 450 Mac clients before
an HTTP response. Exactly 128 succeeded on that forward, matching the Mac's
listen backlog, and all 150 local Thinker clients succeeded. The repeated
trials spread the Mac clients across five and then seven local SSH forwards
to the same QA origin. The application limits were unchanged. The failed
attempt was excluded in full, without stitching in prior successful results.
All three complete runs used new profiles and executed every lookup again.

## Production verification

Cloudflare reported version `bb6c4500-86c9-4202-8df7-3d7b9040e064` at 100%.
Thinker took over through the normal generation-checked promotion. The
verified remote checkpoint named Thinker as writer. Both origins run
`traza:burst-2` with identical image digests. Cloudflare serves the final
preloaded assets. Pegasus was prepared and the post-release monitor
reported no failures. Three scheduler heartbeat writes encountered
temporary SQLite locks during preparation on Pegasus. The sensors
resumed polling before promotion and no failed job runs were observed.

The [quick search](https://traza.nicocerond.workers.dev/consulta) opened
through the customer workspace link at a 390-pixel viewport. Six sequential
public index queries returned ten rows each in 409–700 ms. A fresh live
contract search returned three rows and a verified selection downloaded as
CSV. The full customer journey checked dates, paging, inspection, CSV,
OFAC and the manual UN referral. All six full-workspace SECOP reads were
fresh, with client timings from 1.727 to 6.889 s. These production checks
were separate from the simultaneous QA bursts.

Both hosts received all six verified files covering 9,106,852 rows. Daily
revalidation is scheduled on Thinker. The hourly relay requires an awake
logged-in Mac. The relay and monitor completed successfully. The first
scheduled daily refresh is still to come. The public plan showed US$99 per
organization per month with live payments enabled and Google sign-in opened.
No customer charge, real subscription activation or payout was attempted.
