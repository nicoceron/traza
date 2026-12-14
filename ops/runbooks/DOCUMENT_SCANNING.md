# Customer documents: storage, ClamAV scanning, extraction and the counterparty portal

Customer and counterparty uploads stay in quarantine until a configured ClamAV
`clamd` reports them clean. Nothing in CPDI marks a document clean without a
scanner verdict. Every setting below is optional; when one is absent the product
shows an explicit Spanish *not configured* state and keeps working otherwise.

## 1. Private document storage (required for uploads)

The API composes a separate P03 `TenantDocumentStore` whose only purgeable
prefix is `tenant-documents/`. Keys are server-generated
`tenant-documents/<tenant>/<document>/<sha256>.bin`; client file names never
reach object keys, URLs or public paths.

- Thinker production uses the [managed checkpoint profile](../../deploy/thinker/README.md).
  The supervisor enables this profile only with durable recovery and scanner
  configuration. Quarantined files and completed reports live in separate immutable
  R2 objects. Their manifest is committed with the database. Keep the respective
  owner-only directories separate. The scanner reads only private local files through the API.
  Keep at least 2 GiB of host space free. Do not configure a development store as a fallback.
- The separate S3 profile uses the same private Hetzner S3 settings as report artifacts
  (`HETZNER_S3_*`, `OBJECT_STORE_LOCAL_SPOOL_DIR`). Grant the API credential
  `DeleteObject` on `tenant-documents/*` only; the deletion workflow needs it.
- Development/acceptance only: `CPDI_DOCUMENT_STORE_LOCAL_ROOT=<owner-only dir>`.
  It is ignored when `CPDI_ENVIRONMENT=production`.

Without storage, `/v1/documents/config` reports `storage_configured=false`,
uploads return `DOCUMENT_STORAGE_NOT_CONFIGURED` and the UI hides upload and
request issuance.

## 2. ClamAV `clamd`

Run `clamd` as a private service reachable only from the API processes (for
example a cluster-internal Service or `127.0.0.1`). CPDI uses only the
`zINSTREAM`, `zPING` and `zVERSION` commands over TCP; it never sends file paths.

Minimum `clamd.conf`:

```text
TCPSocket 3310
TCPAddr 127.0.0.1          # or the private service address
StreamMaxLength 25M        # must exceed the 10 MiB upload limit
MaxThreads 4
ReadTimeout 60
Foreground yes             # under systemd/containers
```

Run the official ClamAV image as an unprivileged `clamav` user with only
`clamd.conf` and `freshclam.conf` mounted (the image's `/etc/clamav/certs`
verifies databases) and network access restricted so only the API process can
reach port 3310. The local EICAR/clean-PDF acceptance test above passed against
that image and configuration with all capabilities dropped.

Keep signatures current with `freshclam` (its own schedule and outbound access
to the ClamAV mirrors). A stale database is an operational risk the scanner
version string makes visible (`ClamAV <engine>/<database>` is stored with each
verdict).

API settings (both public and internal processes):

```text
CPDI_CLAMD_HOST=<host or IP>
CPDI_CLAMD_PORT=3310
CPDI_CLAMD_TIMEOUT_SECONDS=60   # optional read timeout, 1–300
```

Setting only one of host/port fails startup (`CLAMD_CONFIGURATION_INCOMPLETE`).
Connect timeout is 5 s, the total per-scan deadline 120 s, chunks are 64 KiB.

Outcomes:

| clamd reply | Document state | Retries |
| --- | --- | --- |
| `stream: OK` | `clean`; PDFs queue text extraction, images need manual transcription | — |
| `stream: <signature> FOUND` | `infected`; never downloadable, extractable or reviewable | none |
| timeout, refused, protocol error | `scan_unavailable` with reason | 3 attempts with 1/5/15 min backoff |
| `size limit exceeded` | `scan_unavailable` (`SCAN_LIMIT_EXCEEDED`) | none; raise `StreamMaxLength` |
| scanner not configured | `scan_unavailable` (`SCANNER_NOT_CONFIGURED`) at upload | analyst may request a rescan once configured |

Acceptance check (operator, with a real daemon):

```bash
CPDI_TEST_CLAMD_HOST=127.0.0.1 CPDI_TEST_CLAMD_PORT=3310 \
  uv run pytest -q apps/api/tests/test_document_scanning.py -k real_clamd
```

The test streams a clean PDF and the industry-standard EICAR test string and
requires `Eicar-Test-Signature`-style detection.

## 3. Processing schedule (P21)

Scanning, text extraction, purges and abandoned-upload reconciliation run in the
private API listener, driven by the Dagster sensor `document_processing_sensor`
(every 30 s, job `document_processing_job`). Like the webhook sensor it starts
**stopped**; enable it after storage and clamd are configured. Each step is a
P05 lease (5 min); a killed run is picked up after the lease expires. PDF text is
extracted by `pypdf` in a separate isolated Python process (60 s CPU, 1 GiB
address space where the platform supports it, 90 s wall clock, 200 pages,
20,000 characters per page).

Upload scratch lives in `<CPDI_WORK_DIR>/documents/intake` and processing
scratch in `<CPDI_WORK_DIR>/documents/processing`, both owner-only. Files are
removed on success, rejection and client cancellation; files older than 15 min
are removed when the API process starts. Reservations whose bytes were stored
but not committed are purged by the `abandon` step after 15 min.

## 4. Counterparty portal

```text
CPDI_COUNTERPARTY_PORTAL_ORIGIN=https://<web origin serving /submit>
```

The origin must be HTTPS (a loopback `http://localhost` origin is accepted only
outside production) and must also be listed in `CORS_ALLOWED_ORIGINS`, or the
API refuses to start. The web server routes `/api/cpdi-counterparty` to a
dedicated gateway that forwards only the `__Host-cpdi-submit` cookie to the
seven portal routes. Links are shown once to the issuing analyst; **CPDI does not
send e-mail**. Vercel serverless functions cap request bodies (about 4.5 MB),
so full 10 MiB uploads need the Node `server.mjs` deployment path.

## 5. Deletion and retention

`POST /v1/documents/{id}/delete` (permission `case:lifecycle`) refuses an active
case hold and counterparty files that are part of a submission, removes the
display name, page text, quotes and values immediately, purges the exact object
bytes and appends an immutable receipt (object hash, size, actor, reason, time,
removed text rows). If the store is unreachable the receipt stays
`deletion_pending` and P21 retries. Revoked or expired requests withdraw their
unsubmitted uploads the same way. Offboarding removes portal sessions; request
links already fail closed for inactive workspaces. Downloaded copies cannot be
recalled.
