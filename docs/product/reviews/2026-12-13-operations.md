# Traza operations review · 13 December 2026

> Historical review before the document and job rollout. See the [production record](2026-12-13-production.md) for the current scope.

**Earlier decision.** The [US$99 monthly organization checkout](https://traza.nicocerond.workers.dev/suscripcion)
is live for a limited Colombian procurement pilot. Keep the [acceptance gates](../../../ops/runbooks/PRODUCTION_ACCEPTANCE.md)
open for broader contractual assurances. Observations below use Bogotá time unless marked UTC.

## Release and rollback

- Wrangler reported 100% of traffic on `8cd123c2-c67e-4c98-8880-d2b09c970560`
  at 21:08. The Worker uses the private `traza-thinker` service and `traza-state` R2 bucket.
  This supersedes `e732e615-6cfa-4c59-8ab8-95ce6fc5738c` and the earlier checkout release
  `8d600bb1-1564-40e2-aa10-32800cb47a3c`.
- Thinker runs one API writer on loopback in the tunnel namespace. The running image
  `traza:thinker-1213-final` matched the staged Linux/amd64 image ID
  `sha256:2f3f59fcf56cfbb62bc1a2cf8324010d328b1044981f8e5ae812cc8fe45e570a`.
  Production mode, Google authentication and R2 synchronization were active.
  A post-release sample showed healthy status, zero restarts, no OOM kill,
  422.5 MiB of 3 GiB in use by the API and 74 GiB free on the host.
- The first build produced a validated 19,393-company directory. Two later attempts
  to refresh it during clean builds hit upstream connect timeouts. The final image
  reused the successful prewarm, recompiled the two updated readers and included
  the current web build. A separate refresh on Thinker succeeded.
- Preserve the previous Thinker image `traza:thinker-1212` with ID
  `sha256:d87efd7fe8eae076fdf6beb14d644c97df23c7dda94903c16f289b54cf6b7f46`
  and the prior host configuration in `/srv/traza/compose.1213.before`.
  Check data compatibility and the source and upload restrictions before any rollback.
  Reverting the edge cache change could reintroduce stale screening responses.
  Follow the [origin runbook](../../../deploy/thinker/README.md) and
  [recovery procedure](../../../deploy/cloudflare/RECOVERY.md). Never start a second writer.

## Browser and source evidence

- Chrome reached the live application in 1.51 seconds and offered sign-in at 1.78 seconds
  in one final first-visit run. Google was reachable. The owner completed Google sign-in,
  saw the unpaid read-only workspace and the US$99 monthly button, and signed out
  on the same origin before the last Worker cache change. The earlier live Polar
  payment form showed the same price. No payment was submitted.
- The final public journey checked the consent control, signed-out access, support,
  privacy, source links, SECOP dates, paging, selection, inspection and CSV attribution.
  Six live SECOP pages returned 20, 20, 2, 20, 20 and 20 rows. Initial upstream
  reads took 2.80–15.55 seconds. Reuse on the final release took 0.43–0.81 seconds.
  Five independent Chrome sessions at widths 375 through 1366 each rendered the same
  20 records and selected the same first result in 136–272 ms from click to results.
  This exercise covered a warm shared query. Different cold searches can queue or fail.
- Axe found zero violations in the selected WCAG A/AA checks across 13 signed-out
  pages at 375 and 1366 px. The keyboard skip link focused main content.
  Authenticated assistive-technology review and representative customer UAT remain open.
- The Supersociedades refresh on Thinker at 01:57 UTC on 14 December read 10 pages
  and 6,679,249 bytes. Of 50,000 rows, 49,948 were usable and 52 lacked a usable name.
  The index contained 19,393 candidates. No raw spools remained. The daily user service
  also reported success. This publication covers a subset of companies.
- An OFAC alias timeout produced a partial HTTP 200. A subsequent browser run saw the
  same partial response without a second origin fill. The final Worker sends
  `private, no-store` for organization responses. The origin can reuse validated
  list snapshots for one hour. The browser verified the header and a successful fresh
  check against 10,146 primary organizations. A repeat browser check reused the verified
  files and counted 11,381 strong aliases. The UN check stayed
  unavailable with no automated evidence and a link to the official list.
  See the [source decisions](2026-12-13-data-use.md).

## Backup and incident response

The old writer stopped cleanly. The replacement restored the checkpoint, both work
archives and the runtime configuration. The stop-to-health command sequence spanned
27 seconds. Customer downtime was not measured. An independent R2 download after the
owner session passed ZIP, tar, SQLite quick and foreign-key checks. The 63,074-byte
checkpoint had one membership and one billing workspace. The Mac monitor read
the 21:10 Worker heartbeat with no failures and a verified 13 December backup.

Two off-host drills ran the application supervisor against private working copies
on the Mac with network disabled, a read-only container root, temporary storage and
no published port. The earlier image opened the daily copy from 02:15:31 between
20:42:00 and 20:42:38. The final image opened a 20:54:58 checkpoint from 21:00:13
to 21:00:25. The newer copy was 5 minutes 15 seconds old at start. Both databases
passed integrity and foreign-key checks. The application reached health and the
repacked ZIP passed validation. Both work archives were empty. Do not infer
document recovery, production cutover time or a guaranteed recovery point.

1. Check Worker health every five minutes via the private heartbeat. The seven
   daily slots rotate after 07:15 UTC. The independent Mac copy and desktop alerts
   depend on the user being logged in and the Mac being awake. The monitor now
   records state before notifying on new failures or recovery. Treat a stale
   heartbeat over 15 minutes, missing backup or failed checkpoint as an incident.
2. For an outage, check the Worker version, tunnel, writer health, disk and the
   last verified archive. Suspend writes if persistence is uncertain. Reconcile
   an ambiguous save before repeating it. Restore only the approved full archive
   and verify a new checkpoint after recovery. Reapply any outstanding deletion
   or suppression requests before reopening access.
3. Check the daily directory job after 08:22 UTC. Investigate row loss, licence
   changes, fill errors or stale revisions before promoting a new source. On a
   partial list result, keep the check incomplete, respect the one-minute cooldown
   and consult the official source if the retry fails. Never issue clearance.
4. For the first real sale, match the Polar paid order and subscription with the
   signed webhook delivery, correct workspace and actual paid access. If they
   disagree, check delivery history and refresh the subscription before any retry.
   Reconcile payout separately. Keep personal and payment details out of this record.
   Prior sandbox exercises are described in the [pilot record](../CLIENT_PILOT.md).

## Privacy operations and scope

The seller approved the published office, telephone and shared privacy inbox on
[Traza's policy](https://traza.nicocerond.workers.dev/privacidad). Keep billing
and ordinary support separate. Identify Traza requests received at datos@cobrify.co,
by mail or by phone. Restrict case access to the handler, verify the applicant or
representative proportionately and avoid collecting identity documents by email.
Record receipt, scope, pending status, deadlines, action, response and closure in
a private register. Check the workspace, processors and recovery copies as applicable.

Apply [Ley 1581, articles 14–16](https://www.funcionpublica.gov.co/eva/gestornormativo/norma.php?i=49981).
Allow 10 business days for inquiries and 15 from the day after receipt for complete
claims. Give reasons and a response date before an extension of at most 5 or 8
additional business days respectively. Request missing claim details within five
days. Refer misdirected claims and notify the applicant within two business days.
Mark a complete disputed record with the pending claim and reason within two business
days through resolution. Document any lawful reason for continued retention.

The review does not establish legal approval of processor agreements, international
data flows or customer-specific use. Obtain qualified review before expanding scope.
Keep document uploads and scanning, stored generated reports, outbound delivery,
scheduled workflow processing, survey microdata and unverified entity coverage out
of the offer. Broad tenant acceptance, sustained load, measured cost, site-wide recovery,
end-to-end alert delivery and an availability commitment still require evidence.
No new paid infrastructure was provisioned.
