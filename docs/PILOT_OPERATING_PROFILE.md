# CPDI zero-client pilot operating profile

Status: active from 2026-08-29 until an upgrade trigger is met

## Provisioning status

Oracle provisioning is waiting on external host capacity as of 2026-08-29.
Colombia Central (Bogota) is confirmed as the tenancy's home and only subscribed
region, and Oracle permits Always Free compute only in the home region.

- Two `VM.Standard.A1.Flex` attempts at 2 OCPUs and 12 GB failed with Oracle's
  exact `Out of capacity ... in availability domain AD-1` API error.
- One smaller A1 attempt at 1 OCPU and 6 GB failed with the same capacity error,
  proving that the block is the regional A1 host pool rather than the requested
  allocation size.
- The Always Free `VM.Standard.E2.1.Micro` fallback is not offered by the shape
  selector for compatible Oracle Linux images in this region/account.
- No instance, VCN, subnet, boot volume, or other billable resource was created
  by the failed attempts.
- The `Retry CPDI Oracle Always Free` thread heartbeat retries the exact free A1
  deployment every 30 minutes. It is forbidden from upgrading the account,
  choosing a paid shape, or exceeding Always Free limits, and pauses after a
  validated deployment succeeds.

## Decision

CPDI currently has no client, contractual uptime commitment, irreplaceable customer
state, or approved production data workload. The platform therefore runs as a
zero-cost engineering and sales pilot on one Oracle Cloud Always Free Ampere A1
instance in the Colombia Central (Bogota) region.

The target allocation is 2 ARM OCPUs, 12 GB of memory, and an Always Free boot
volume within the tenancy's 200 GB combined block-volume allowance. The deployment
must use certified `linux/arm64` images. The existing `linux/amd64` release is not
reused through emulation.

This profile does not relabel the production gates in
`docs/demo/PRODUCTION_BACKLOG.md` as passed. It provides a real, externally
reachable pilot while retaining fail-closed product and data controls.

## Workload boundary

- Run FastAPI, Dagster code/web/daemon, Nginx, and the required local state stores.
- Keep ingestion and materialization concurrency at one unless measured evidence
  supports a higher bounded value.
- Keep DuckDB analytical execution at one or two threads.
- Prefer source APIs and bounded previews.
- Materialize only datasets selected for a named decision journey.
- Do not train or fine-tune foundation models on this host.
- Do not bulk-download the complete public-data registry.
- Do not retain irreplaceable customer decisions, regulated case files, production
  credentials, or records subject to contractual retention.

Local state is disposable during this profile. Code, contracts, release evidence,
and reproducible source manifests remain outside the VM. A VM loss may require a
clean rebuild and must not be represented as a passing recovery posture.

## Resource policy

The combined container limits must leave memory for the operating system, Nginx,
Docker, filesystem cache, and transient DuckDB/report work. The pilot target is no
more than approximately 8.5 GB of combined container memory limits, with serial
batch execution and bounded temporary storage.

Disk alerts are required at 70% and 85% usage. Temporary downloads and run-scoped
work directories may be removed only after their referenced immutable evidence is
verified or the failed run is explicitly abandoned.

## Upgrade triggers

Move to the production VPS and private object-storage architecture before the first
of these events:

- a client depends on the service or receives an uptime, recovery, security, or
  retention commitment;
- the system retains irreplaceable reviewer decisions, cases, audit history,
  production checkpoints, or customer credentials;
- sustained memory use exceeds 9 GB or disk use exceeds 140 GB;
- sustained CPU saturation, queue delay, or API latency breaches the accepted
  pilot thresholds;
- more than one ingestion/materialization worker must run concurrently;
- a promoted decision journey requires durable raw/lake/report artifacts;
- public production access, compliance use, person-level processing, or external
  report distribution is approved.

At that transition, G7-G10 require new evidence: representative-user and
accessibility acceptance, production load/cost/live-source testing, off-host
replication plus isolated restore with measured RPO/RTO, and legal/privacy/source-
terms/release-owner approval.

## Cost decision

The infrastructure budget for this profile is zero. Paid compute, paid object
storage, high availability, and horizontal scaling are deferred until an upgrade
trigger provides an evidence-backed reason to incur them.
