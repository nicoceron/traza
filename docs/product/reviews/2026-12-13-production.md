# Traza production release · 13 December 2026

[The public subscription](https://traza.nicocerond.workers.dev/suscripcion)
offers a Colombian procurement workspace at US$99 per organization per month.
See [customer onboarding and billing evidence](../CLIENT_PILOT.md),
[source decisions](2026-12-13-data-use.md) and the
[earlier operations review](2026-12-13-operations.md). Times below use Bogotá.

## Recovery and browser load verification

Wrangler assigned 100% of production traffic to
`b4cca07d-721a-4ae1-b582-84a87793f7b2`. Both hosts use the same
`traza:rapid-10` API image
`sha256:a44ee5c5e0fa454000362e45b6dce66648df3333839f1e4010089aee1599150f`. The jobs
image stayed unchanged. The [origin runbook](../../../deploy/thinker/README.md)
describes the prepared standby, generation checks and recovery procedure.

### What failed during rollout

- The first production burst on the previous API rejected five of 24 searches
  at the concurrency gate. A 12-search first revision still rejected four
  cold searches in isolation. With 24 search slots and eight reserved for
  other routes, the isolated browser exercise passed all 72 selections.
  The slowest first-wave selection took 24.99 seconds.
- The first warm switch reached Google in 7.2 seconds but lost the internal
  callback listener. The database restore had replaced the registration
  made on the standby copy. This drill failed. A second revision deferred
  the entire database and catalog startup. Google returned after 21.4 seconds
  on Pegasus and 61.1 seconds on Thinker. Both switches exposed a 503.
  The final implementation prepares the catalog first and defers database
  bootstrap and reader credentials to the elected snapshot.
- An earlier 32-browser burst exhausted the government adapter's retries
  on purchasing plans. Twenty-two searches completed, one failed and nine
  were held by the one-minute query cooldown. A later page-load attempt
  received one configuration 429. A separate burst completed 88 of 96
  searches because 32 readiness checks consumed part of the shared request
  allowance. Fixed startup GET paths now have independent per-visitor windows.
  The source cooldown and the normal public rate limit remain in force.
- During image transfers the scheduler reported SQLite heartbeat contention
  on Thinker. Check the scheduler logs and the independent monitor after
  image imports. Do not infer working automation from the public API alone.

### Final production drills

Both controls stopped the outgoing job runner and API with the local
controller on a timed pause. The Worker elected the peer automatically
with reason `unavailable` in both directions. Time zero below is the Docker
API exit. Both exits had status 0. The previous 132-second observation
used the same endpoint, arrival at Google in Chrome.

| Route | API exit | Election | Ready in Chrome | Google sign-in | Elapsed to Google |
|---|---|---|---|---|---|
| Thinker to Pegasus | 23:21:42.559 | 23:21:44.346 | 23:21:47.911 | 23:21:50.241 | 7.68 s |
| Pegasus to Thinker | 23:23:32.479 | 23:23:35.953 | 23:23:40.379 | 23:23:42.004 | 9.52 s |

Measured from the stop command instead, these intervals were 8.91 and
11.24 seconds. Both first readiness responses were HTTP 200, the plan
loaded and the signed-out session check returned the expected 401.
The sign-in flow stopped at Google. No customer account was used.
The authenticated supervisor restored the elected checkpoint before
opening the listener. Each independent R2 download passed integrity checks
and matched its elected writer. The checkpoints had one membership, one
billing workspace, no registered receiver subscriptions and no file references.

Recovery times cover the interactive sign-in path only. The scanner,
background jobs, directory refresh and screening refresh resume separately.
Large attachment restores, a simultaneous power or internet failure, a
Cloudflare outage and a real payment during recovery were outside this
exercise. Open results may need a new search after a switch. Never retry
an ambiguous purchase or write without reconciling it first.

### Production volume exercise

The [browser exercise](../../../scripts/e2e/volume.mjs) ran from one office
IP using isolated Chrome contexts and five viewport widths from 375 to
1,366 pixels. Each visitor selected a scope, submitted a search, checked
the term, stage, HTTP cache policy and row count, selected the first
result and waited for the CSV selection control. Times include the browser
click, upstream work, rendering and selection. Repeated rows are counted
each time the browser renders them. A reused result can still be waiting
for the first caller's lookup to finish.

On Pegasus, five visitors first opened the same process search. Then 32
visitors submitted three synchronized waves of searches, repeating the
earlier test that had hit the shared rate window. All 96 completed in
45.39 seconds from the first wave, rendering 1,920 rows. Three distinct
scopes produced two new source results. The browser median was 2.056 s,
p95 was 5.873 s and the maximum was 5.962 s. Peak sampled API container
memory was 988.9 MiB.

While the Thinker test ran, a separate [customer journey](../../../scripts/e2e/client-journey.mjs)
checked the mobile offer, signed-out checkout guard, support, privacy,
recent and upcoming results, pagination, buyer inspection, an actual CSV
download with attribution, the OFAC alias check and the manual UN handoff.
All six procurement responses carried `private, no-store` with cache status
`BYPASS`. These additional requests are excluded from the volume counts.

On Thinker, 24 visitors submitted 25 synchronized waves over 398.9 seconds.
All 600 searches and selections passed, 200 per procurement stage. They
rendered 12,000 rows, including repeats. There were 27 distinct scopes
across nine terms, with 27 new results and 573 shared or reused results.
Peak sampled API container memory was 897.4 MiB. Both hosts had zero
container restarts and no out-of-memory termination after promotion.

| Thinker measurement | Median | p95 | Maximum |
|---|---:|---:|---:|
| Initial form ready | 0.76 s | 1.04 s | 1.05 s |
| Submit to response headers | 1.59 s | 6.27 s | 15.92 s |
| Submit to completed selection | 1.83 s | 6.33 s | 15.98 s |
| Newly fetched selection | 4.39 s | 9.51 s | 15.98 s |
| Reused selection | 1.82 s | 6.21 s | 15.98 s |

See the [per-wave browser results](2026-12-13-volume.json). These bounded
read-only checks do not measure hundreds of distinct upstream queries at
once, a full workday, paid customer traffic or bulk private writes. The
source can still be unavailable. Do not promise a throughput or uptime SLA.

At 23:31 the independent monitor reported zero failures and a verified
daily backup. Thinker remained active with both refresh services successful
and all four sensor checks polling. Pegasus was prepared. The latest R2
checkpoint passed integrity checks with the Thinker generation. The last
fresh browser reached readiness in 1.071 seconds, offered sign-in in
1.566 seconds and reached Google.

## Post-switch verification at 22:39

Wrangler confirmed 100% of traffic on `d68fc141-dd30-41bc-a106-a313edccda0d`.
After the switch back, the edge initially served a first page retained by the
other origin. The active server correctly refused to combine snapshots.
The final Worker and browser exclude buyer discovery from HTTP caches.
All six production reads returned `private, no-store` with cache status
`BYPASS`. The active API still reuses verified results. The public journey
passed the two-page, date, selection, inspection and attributed CSV checks.
An unsaved search open during a switch may need to be run again.
The direct origin proxy source also carries this policy for future image
builds. The Worker enforces it on the current production images.

The first cold OFAC refresh after return exceeded its transfer deadline.
The background primary-file deadline is now 280 seconds within the seven-minute
service budget. The retry completed both files in nine seconds. Chrome checked
10,146 organizations and 11,381 strong aliases and offered the manual UN link.
The directory published 19,393 candidates. Automated accessibility checks
on the preceding release found zero violations on 13 public routes at two widths.
The independent monitor confirmed the current writer, standby, jobs and backup.
The post-release download passed verification with writer Thinker, one membership,
one billing workspace and SHA-256 prefix `4437c186dff97aeb`.

## Delivery and automatic recovery at 22:34

Wrangler confirmed 100% of production traffic on
`3e072740-d849-430f-a293-9900652df579`. Both hosts have the same API image
`sha256:25566fec0cf1fbf20c347c9e7f7c381b341725f48c1471c79afdfe916c3ce49e`
and jobs image
`sha256:a0920a36a395b6ecef451b34b6b86bff478342774d22e4d43e7a4543e4c889e9`.
The new Pegasus project uses a dedicated private tunnel. The retired project stays off.
The [runbook](../../../deploy/thinker/README.md) describes the controller and recovery.

A disposable workspace administrator used Chrome to save a case, enable
future revision deliveries, save another revision, read the accepted attempt
and revoke the subscription. The real Dagster scheduler and HTTPS Worker
completed the delivery with HTTP 200 on attempt one. The R2 test receipt
matched the event ID and payload SHA-256. QA used a separate key and receipt
namespace. Its temporary key and isolated volumes were removed. The live
scheduler polled the queue on both hosts. No production cases were enrolled.
The browser exercise covered saved revisions. A live change from an external
watch source and a paid tenant delivery remain unobserved.

The primary API stopped at 22:29:08 and exited cleanly. Chrome observed 503.
The Worker recorded a failed probe at 22:29:32 and promoted Pegasus at
22:30:24.829 with reason `unavailable`. Its supervisor restored the database.
Chrome observed readiness at 22:31:16.781 and Google sign-in at 22:31:19.746.
Five independent browser sessions completed a shared public search on Pegasus.
API, scanner, signature updates, scheduler, public refreshes, heartbeat and
the independent monitor all recovered. The planned switch back to Thinker at
22:33:15.311 reached Google sign-in by 22:33:42.883. A fresh visit offered
sign-in in 1.174 seconds. Pegasus returned to tunnel-only operation.

The downloaded checkpoints passed integrity checks before switching, on
Pegasus and after return. Each contained one membership and one billing
workspace. The restored writer metadata matched the selected generation.
The remote archive contained no live attachments. Separate storage exercises
below cover file recovery. The drill stopped the API and jobs with the
controller temporarily paused. It did not disconnect site power, Cloudflare
or the shared internet connection. The observed recovery time is one sample. No uptime guarantee applies.

## Storage and screening release at 22:00

Wrangler reported 100% of traffic on `12748b2d-346c-4040-bb8b-85796ee2d35b`.
The sole API runs image `sha256:30aa2e3a9b41853071d728cba73d46aec4ae10bd3950bbe55b09beddb7f74fe9`.
The jobs image is unchanged. The shared attachment ceiling has been removed.
The individual upload limit remains 10 MB. Private files now have separate,
immutable R2 objects. The database ZIP contains checksummed references.
Local volumes keep a verified working copy across restarts. The API preserves
2 GiB of free host space. Storage, traffic and upstream source limits still apply.
The [recovery runbook](../../../deploy/cloudflare/RECOVERY.md) covers the format
change. Always preserve both the ZIP and its referenced objects.

### What was observed

- Before and after draining the previous writer, independent downloads passed
  archive and database checks. The new writer restored the original database
  and produced a v3 manifest. The 22:05 download was 64,369 bytes, SHA-256
  prefix `1fa05fbc22aa4916`, with one membership, one billing workspace
  and zero production file references. A genuine paying customer's private
  upload through the live Worker remains unobserved. The live Mac monitor
  read a successful 22:05 Worker heartbeat. The API, scan engine, definitions
  and scheduler were healthy. All three signed sensors resumed polling.
- An isolated Thinker stack with the release image and local recovery store
  migrated an old 248,159-byte backup. Both reports and the supporting PDF
  matched their pre-migration SHA-256 values after the change. Desktop and
  mobile document and report screens had zero axe findings or overflow.
- The [browser journey](../../../scripts/e2e/private-artifacts.mjs) uploaded
  six different 9,184,558-byte PNGs. They totaled 55,107,348 bytes. A checkpoint
  immediately after the uploads was 80,812 bytes. All six scan runs succeeded.
  With both QA file volumes removed, the application restored 11 objects.
  Chrome downloaded each additional file and checked every byte hash.
- The first removal deleted the file, but the UI reported an integrity error.
  The operation receipt identified the withdrawal while the response already
  contained its completed successor. The fixed client verifies the chain,
  reads back the exact completed revision, and checks that the file is
  unavailable. The next removal was confirmed in Chrome. Two more cold
  restores returned 10 and then 9 objects. Neither removed name returned.
  The remaining downloads matched. The isolated stack and volumes were removed.
- Production Chrome checks reached Google, verified consent and the published
  offer, used SECOP pages and CSV, and exercised five concurrent visitors.
  The 26 automated public accessibility checks had no findings. The first
  cold OFAC transfer timed out. The new [scheduled refresher](../../../deploy/thinker/refresh_screening.py)
  successfully downloaded both publications and the browser confirmed
  10,146 organizations and 11,381 strong aliases. UN review remains manual.
  A failed refresh never extends the one-hour evidence window.

## Earlier release on the same day

Wrangler confirmed 100% traffic on `ac29924b-81a5-4863-a657-b3333bf6f53b`
and the live bindings for traza-thinker and traza-state. The preceding Worker
`fef79ce2-f004-455c-b074-2dd61191398c` introduced document disclosures and
mobile fixes. The final update made the shared capacity explicit on the offer.
Thinker hosts the only active writer in /srv/traza. No additional paid server
was provisioned. Existing storage, traffic and electricity can incur costs.

| Service | Verified running image ID |
| --- | --- |
| API | `sha256:a9ce20c306cddef321a949d27a2492d1f712d79b38a0398c0f3c44c284a1a464` |
| Dagster | `sha256:066e2ff57f4858f2a81ba40497dc58341a4008c10c9c15bc7bb9ab7e4b2e1370` |

The tunnel was running. API, ClamAV, FreshClam and Dagster were healthy.
The scanner used ClamAV 1.5.5 with daily revision 28210 during deployment.
The draft and decision expiry jobs succeeded. Signed document, investigation
and scheduled watch checks reached the internal listener and found no due
work. Paid watch and investigation results still need a real customer workload.
The directory timer reported success at 08:22 UTC. The packaged projection
had 19,393 company candidates. It covers a subset of Colombian companies.

Pegasus still had a retired stack attempting to synchronize with an obsolete
checkpoint version. The Worker requires a matching ETag. The old writer's final
sync failed. Its API and tunnel were stopped, the directory timer disabled and
the stopped containers preserved. Do not restart this stack or treat its state
as current. Reconcile any unique older records separately before discarding it.
The previous Thinker image `traza:thinker-1213-final` was retained for recovery.
See the [host runbook](../../../deploy/thinker/README.md) before any rollback.

## Browser evidence

- On the final release Chrome showed the sign-in control in 1.25 seconds and
  reached Google. The consent checkbox controlled signup. Signed-out checkout
  was unavailable. Customer support, privacy details and seven source links
  were present. The earlier signed-in owner opened the live Polar checkout.
  No production card transaction was attempted.
- The [customer journey](../../../scripts/e2e/client-journey.mjs) exercised
  six SECOP pages, selection, inspection and CSV. Newly fetched results took
  2.26 to 13.90 seconds. Reused pages on the final release took 303 to 874 ms.
  Five independent browser contexts completed the same warmed search. There
  is no 100-query daily buyer quota. The upstream source can still fail or
  throttle. The replay checked 10,146 OFAC primary organizations and 11,381
  strong aliases. The UN check requires a manual visit.
- Two independent Chrome sessions alternated the offer and a real SECOP search
  across the frontend update. All 60 visits passed over 437 seconds. The offer
  median was 622 ms and p95 was 1,847 ms. Search median was 791 ms and p95
  was 2,777 ms. The slowest search took 8,031 ms. The sample includes browser
  interaction and repeated use of the same term. It cannot establish cold
  publisher performance or a service-level guarantee.
- Chrome and axe found zero automated findings on 13 public routes each at
  375 and 1366 pixels. The keyboard skip link focused the main content.
  Manual assistive technology review remains open.
- In a separate Thinker stack, an analyst created a case from a real search,
  assigned follow-up, recorded a decision, downloaded PDF and HTML reports,
  uploaded a PDF and confirmed quarantine prevented download. Dagster ran
  scanning and extraction. A fresh production-image API restored the isolated
  246,427-byte checkpoint, reopened the case and returned the same files and
  text. A second upload completed without a page reload. Both authenticated
  views passed axe and horizontal overflow checks at both widths. The exercise
  used a disposable analyst and private sandbox storage. No production client
  documents were used. The temporary stack and volumes were removed.

| Restored file | SHA-256 before and after recovery |
| --- | --- |
| PDF report, 150,472 bytes | `f5a567a146bcee291bb3e1e1e73d51780d2342f7ba46a5ff222e547274d4675c` |
| HTML report, 4,990 bytes | `46906bcaec612a37a4dfb8f01e8ac07a9233d0b4baef26122d88c8a8be4f23d1` |
| Uploaded supporting PDF | `edf628af68417003f576ffdb4fd2061c8960836ef74025de3e864648dbfd1d5e` |

## Recovery and commitments

The Thinker writer exited cleanly before replacement. The new API restored
both file namespaces, configuration and database. A fresh remote download
after the final Worker deployment passed ZIP, tar, SQLite quick checks and
foreign key checks. It was 63,717 bytes with SHA-256 prefix
`429cc1fef51d545e`, one membership and one billing workspace. These counts
do not indicate a sale. The Mac monitor timed out under heavy local load.
After switching its launchd scheduling to Standard it read the 21:40 Worker
heartbeat and the Sunday recovery slot with no failures. It also verified
host services, sensor activity, directory status and storage. Alert delivery
depends on an awake Mac. The later failover drill supersedes the single-host configuration.

The earlier shared file limit was replaced by the storage release described above.

## Remaining commercial evidence

Keep delivery opt-in and restricted to the Traza receiver. Reconcile the first genuine order, signed
webhook, access change and payout separately. Document client acceptance,
role and tenant coverage, actual billing and sustained capacity before any
volume or uptime commitment. Have qualified counsel review processing terms,
international data flows and customer-specific redistribution. Restrict
automated source use to the [reviewed inventory](2026-12-13-license-inventory.json).
Unlicensed ingestion, automatic UN screening and survey microdata remain excluded.
