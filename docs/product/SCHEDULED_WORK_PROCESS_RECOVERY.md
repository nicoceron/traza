# Scheduled watch process recovery

This is a bounded local R043/R059/S30 acceptance slice. It exercises the existing
Dagster daemon, gRPC code location, DefaultRunLauncher, queued coordinator,
`scheduled_watch_sensor`, `scheduled_watch_job`, signed P20 callbacks and P05
watch/usage transactions. It does not establish deployed continuous monitoring,
provider availability or customer acceptance. Other sensors remain stopped.

## Failure boundary and deadline

The locked Dagster 1.13.17 gRPC server notices a dead child run worker while the
server survives. Killing both loses that server's in-memory process tracking.
DefaultRunLauncher cannot perform worker-health checks; a STARTED run can then
remain indefinitely, and the existing sensor correctly refuses another attempt
while a prior run is active. P05 lease expiry alone cannot clear that Dagster run.

Dagster's normal monitoring loop still applies job timeouts with this launcher.
The scheduled job therefore has a `dagster/max_runtime` tag of 1800 seconds.
The nominal callback envelope is three 180-second HTTP attempts plus 1+2 seconds
backoff, repeated by at most three op attempts with two 30-second retry delays:
1689 seconds. The job ceiling leaves 111 seconds for ordinary local overhead and
bounds the active Dagster attempt. HTTPX's per-I/O inactivity timeout is not a total request
deadline, so this arithmetic is not a claim that trickled HTTP responses already
have a strict elapsed bound. The job-level ceiling ends Dagster's active-run
state; it does not itself establish that remote API work stopped.

Monitoring polls every 120 seconds in the deployed configuration; a timeout is
therefore not observed at precisely second 1800. It records a failure through
Dagster's normal instance/event APIs even when the old code server cannot
terminate the absent run. It does not prove an unreachable worker was killed.
P05's five-minute leases, captured revision, attempt tokens, maximum three
scheduled attempts and idempotent accepted source operation remain authoritative.
No direct Dagster/P05 database update may fabricate a failed/completed run.

Cancelling a Dagster delivery and pausing a private watch are distinct actions.
An API request already admitted by a cancelled delivery may finish. Its outcome
must reconcile without another source call or usage unit. Pausing the watch uses
its existing versioned command and fences future/late acceptance according to
P05's normal rules; stopping the sensor alone is not a source cancellation.

## Cancellation retry correction

The first actual daemon cancellation probe exposed a defect in the former
blanket `RetryPolicy`: locked Dagster 1.13.17 explicitly converts
`DagsterExecutionInterruptedError` and `KeyboardInterrupt` to a retry when an op
has that policy. The cancelled delivery entered STEP_RESTARTED 30 seconds later.
Its P05 result was already committed and did not bill again, but cancellation
was not honored. The failed probe is retained separately from passing evidence.

This job now requests another op attempt only for the callback client's typed
`CALLBACK_DELIVERY_FAILED`, keeping the same ticket, attempt and run ID.
Pending/running receipts retain their explicit bounded retry. Rejected or
misbound callbacks and failed source outcomes stay terminal; cancellation
BaseExceptions propagate to Dagster. The actual cancellation probe requires a
CANCELED run, no STEP_RESTARTED and zero automatic callbacks after termination.
One deliberate signed reconciliation then proves the retained P05 result and
usage remain unchanged; cancellation cannot be interpreted as no commit.

## Executable acceptance scope

Use fresh local directories, loopback-only listeners and newly generated local
credentials. Source transport uses the existing clearly synthetic OFAC/UN
fixtures; all parsers, source cache, signed callbacks, dispatch and usage paths
remain real. No production state, configured receiver, external provider or
scheduler activation is used.

The acceptance must retain run IDs, worker process IDs, dispatch/attempt tags,
daemon heartbeats/ticks, terminal Dagster events, source-call counts and exact
watch/work/usage receipts. It must drive the daemon normally rather than calling
`sensor.evaluate_tick`, `execute_in_process` or `report_run_failed` itself.

1. Let the daemon create and launch a due watch. At a raw-source spool barrier,
   verify the exact run and P05 claim are live before killing its owned worker
   and code-server process group together, plus the isolated API process.
2. Restart the same code location and API over the same local retained state.
   Preserve the real 1800-second production job tag. Observe the monitoring
   daemon fail the orphaned STARTED run and the next sensor tick launch attempt 2
   after both real leases expire. No injected run timestamps or clock changes.
3. Verify one accepted revision and one unit, an honest interrupted attempt with
   unknown source-call count, unchanged original scope, cleaned source scratch
   and a genuinely successful replacement run. Restart the daemon and confirm
   no duplicate occurrence or usage.
4. Exercise an ordinary worker cancellation and pause/reconciliation separately;
   record whether already-admitted API work completes, never infer its outcome
   solely from the Dagster terminal state.

References: [Dagster run monitoring](https://docs.dagster.io/deployment/execution/run-monitoring),
[Dagster GraphQL execution/cancellation](https://docs.dagster.io/api/graphql),
[scheduled-work contract](SCHEDULED_WORK.md), and
[batch process recovery](BATCH_PROCESS_RECOVERY.md).

Run each opt-in process scenario from the repository root with a new absolute
artifact directory. The crash scenario takes about 35 minutes because it keeps
the actual 1800-second job deadline and production monitoring/sensor intervals;
there is no accelerated clock or edited Dagster timestamp. The cancellation
scenario normally takes about 90 seconds. Both copy only Dagster storage paths
and the gRPC address into an isolated instance, keep all other sensors stopped,
retain source-file hashes and refuse existing/noncanonical output roots.

```sh
uv run python -m tests.acceptance.scheduled_work --scenario crash \
  --root "$PWD/artifacts/scheduled-crash-acceptance"
uv run python -m tests.acceptance.scheduled_work --scenario cancel \
  --root "$PWD/artifacts/scheduled-cancel-acceptance"
```

These commands create fixture-only P05 state and loopback services; they are not
production deployment or customer runs. The API request-path acceptance starts
from initialized state and does not exercise unrelated API startup maintenance.

## Local acceptance on October 2

The real crash scenario passed from 13:44:23 to 14:17:38 UTC, retaining
`artifacts/scheduled-crash-r2/receipt.json`. Normal monitoring ended the orphan
after 1915.995 seconds (the 1800-second tag plus polling delay). The replacement
started after that terminal event with the same dispatch and attempt 2. It
advanced the case from revision 1 to 2, billed one unit, retained the interrupted
zero-unit/unknown-source-call outcome and removed only the orphan source scratch.
Original-ticket reconciliation and a restarted daemon's next real sensor tick
left the accepted state unchanged. No manual clock or run-state change occurred.

The initial cancellation probe `scheduled-cancel-r1` remains failed evidence of
the blanket-retry defect. The corrected real cancellation probe
`scheduled-cancel-r2` reached CANCELED in about one second, with no STEP_RESTARTED
or automatic callback after cancellation, and preserved its already-committed
P05 result. A subsequent fixture setup attempt (`scheduled-cancel-r3`) failed
because raw random secret bytes ended in whitespace trimmed by the file loader.
Fixture secrets now use hex encoding; no production secret loader changed.
The crash receipt's original controller is retained as `tested-controller.py`
beside that receipt. Only fixture credential encoding changed afterward.
The final controller then passed `scheduled-cancel-r4/receipt.json` at
14:20:18 UTC: cancellation became terminal in 1.082 seconds, deliberate signed
reconciliation returned the original completed result, and the next actual
sensor tick after a normal versioned watch pause produced no further callback,
source fetch, accepted revision or usage.

The related P21, signed-route and P05 scheduled-work suite passed 138 tests.
Ruff, formatting and package-boundary checks passed. These receipts establish
the bounded local process scenarios, not deployed continuous operation or all
conditions of R059/S30.
