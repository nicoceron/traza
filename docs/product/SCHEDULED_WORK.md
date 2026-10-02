# Scheduled private watches

R059 uses the existing Dagster daemon, `scheduled_watch_sensor` and
`scheduled_watch_job`. There is no API timer or second scheduler. Definitions
load with the sensor **stopped** until an operator explicitly enables it.
Deployment of the new API and Dagster images is required before enabling it;
existing pinned deployment images do not acquire these changes from Git alone.

## Runtime boundary

The additive topology is declared in `ops/runtime-product-extension.json`.
It adds `api-internal` and records the daemon's health dependency, private network
namespace, exact entrypoint, host-port prohibition and shared API configuration.
The frozen `spec/native-stack-r1/RUNTIME_REGISTRY.json` is unchanged; the release
integration check compares the exact union and validates the extension's
security-relevant configuration and production overlay.

The API image exports two independent ASGI applications from
`ops.runtime.api_entrypoint`: public `app` on 8000 and private `internal_app` on
8001. They use the same composition, P05 database and real organization source
adapter. Startup composition is serialized with a local filesystem lock;
normal application writes use existing SQLite transactions. Private listener
startup is idempotent and preserves the bootstrap credential.

Compose runs `api-internal` in API's network namespace with no host port. The
Kubernetes API pod runs it as a second container with a separate secret tmpfs;
`api:8001` is exposed only through its ClusterIP service. The public app and
edge proxy never expose `/internal/` routes. `INTERNAL_CALLBACK_URL` is
`http://api:8001`; the existing mounted callback secret must match in API and
Dagster. Local operators may bind the private listener to loopback instead:

```sh
uv run uvicorn ops.runtime.api_entrypoint:internal_app --host 127.0.0.1 --port 18081
```

Use the same state, pepper and source configuration as the public API, and set
the Dagster process's `INTERNAL_CALLBACK_URL=http://127.0.0.1:18081`. Never expose
this local port through the public proxy. `CPDI_ORGANIZATION_READS_ENABLED=true`
is necessary for real scheduled source execution; without the adapter the
signed endpoints return `REPEATED_WORK_DISABLED`.

## Authorization, retries and truthfulness

P20's `RepeatedWorkService` is the execution owner for both the authorized
`/v1/batches/{id}/execute` endpoint and signed watch dispatches. P21's
`build_repeated_work_job` only delivers the opaque scheduled ticket through
`SignedReportStateCallbackClient`; it does not claim or refresh individual rows.
The old internal `RepeatedWorkExecution`, `RepeatedWorkGateway` and
`WorkflowRefreshProducer` prototypes were removed after a repository reference
and package-export audit found only their two synthetic tests. They were not
declared package exports or frozen interfaces. The actual scheduled job/sensor,
signed callback transport, execution service and durable P05 contracts remain.

Each tick scans at most ten due watches with a durable pagination cursor. P05
issues opaque dispatch tickets pinned to watch configuration, due time,
original creator and current owner. Polling does not fetch sources. The signed
worker request supplies only ticket and bounded attempt number; it cannot
select a tenant or principal. HMAC signatures bind method, path, body and actual
Dagster run ID. Current tenant membership, principal activity, API-client expiry,
case visibility and permissions of **both original creator and current owner**
are checked before source work and again when recording the dispatch outcome.
Source policy checks still run through the normal shared screening service.
Revocation fails closed; the scheduler never substitutes a tenant administrator.

P05 alone changes application state. The API closes the dispatch transaction
before invoking the existing source refresh service. Source refresh identity and
captured case revision survive crash replay. Five-minute leases permit recovery;
Dagster's genuine run status prevents redispatch while a run is still active.
Each occurrence has at most three Dagster attempts, with two bounded step
retries per run for uncertain callback delivery or pending/running receipts.
Cancellation, rejected callbacks and failed source outcomes do not use those
step retries. A 1800-second job runtime limit lets normal Dagster monitoring
end an orphaned active run after its code server disappears; it does not prove
the API stopped or override P05 leases and receipts. See the bounded
[actual-process recovery acceptance](SCHEDULED_WORK_PROCESS_RECOVERY.md).
Repeated signed delivery returns the original result. An
operator may pause/edit/resume a failed watch for a new configuration occurrence;
a watch whose original creator was revoked requires a newly authorized watch.

A successful orchestration receipt means the source operation reached its
persisted outcome. It does not turn partial/failed source evidence into success.
Watch `last_success`, `last_error`, freshness and next due time come from the
persisted source result. Partial or unavailable source collections never imply
removals. Meaningful changes retain deduplicated, auditable acknowledgement and
owner/receipt. Usage counts accepted source refreshes, not provider HTTP calls;
one source refresh may download multiple files or retry.

## Enable and verify one bounded run

1. Deploy matching new API/Dagster images and apply migrations through normal API
   startup. Verify `/internal/health/details` on the private listener's port 8001
   from the backend network, and verify the same path on the public
   listener returns 404. A missing or invalid signature must not execute work.
2. In the authorized private workspace, create one enabled due watch for an
   existing relationship case with a current policy and accessible owner. Confirm
   the expected original creator remains active. Keep other watches paused for a
   single-watch acceptance run.
3. Start only this sensor using the existing Dagster workspace:

   ```sh
   docker compose exec dagster-daemon dagster sensor start \
     --workspace /etc/cpdi/dagster/workspace.yaml scheduled_watch_sensor
   ```

   Kubernetes equivalent:

   ```sh
   kubectl -n cpdi exec deployment/dagster-daemon -- dagster sensor start \
     --workspace /etc/cpdi/dagster/workspace.yaml scheduled_watch_sensor
   ```

4. Inspect an actual `scheduled_watch_job` run, its opaque dispatch/attempt tags
   and callback result. Verify the private watch's source checks, saved case
   revision, `last_success` or explicit source error, usage and any meaningful
   changes. Reload both API and Dagster and verify persisted readback. A queued
   job, health response or green unit test is not evidence of a successful source
   refresh.
5. Stop the sensor after the bounded acceptance run if continuous scheduling is
   not intended; replace `start` with `stop` in the command above. Pausing a watch
   separately prevents its execution even if a queued ticket is delivered later.

For failed runs, examine safe error codes and current membership/policy/source
availability before resuming. Do not edit SQLite tickets or invent completion
receipts. Existing P05 and Dagster databases remain subject to the established
local-storage, backup and restore requirements.
