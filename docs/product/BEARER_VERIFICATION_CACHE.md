# Bounded API credential verification proofs

P05 still verifies operator/service credentials with the existing peppered input
and `PasswordHash.recommended()` Argon2 verifier. The
[pwdlib guide](https://frankie567.github.io/pwdlib/guide/) defines that verification
boundary. The cache below is a CPDI implementation decision, not an authentication
mechanism prescribed by pwdlib. Customer OIDC sessions are unchanged.

Only a successful cryptographic match is reusable: one process-local LRU holds
at most 256 proofs for 30 monotonic seconds after verification. Each key is a
process-secret HMAC over the credential ID, presented token's peppered input and
exact stored Argon2 verifier. Neither raw tokens, peppered inputs, verifiers,
principals nor authorization decisions are retained in this cache. A changed
credential, token, verifier or pepper requires a new match. Failed or exceptional
verification never inserts a proof; restart empties all proofs.

Each request still reads its current credential/principal rows and validates
active/revoked/expiry state, managed service-account issuer/scope/tenant state,
and ordinary route resource/purpose permissions. These checks use the request's
SQLite snapshot as before. No principal or permission decision is reused, and
cache expiry is independent from credential expiry. This retains server-side
revocation and expiration, consistent with the
[OWASP session-management guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).

Concurrent misses for the same proof share one expensive verification. The
cache lock does not cover hashing, and unrelated credentials can verify in
parallel. At most 16 proofs may be in flight; a full admission set or a follower
waiting beyond five seconds fails retryably. Existing API rate and concurrency
limits still apply. The cache never persists to SQLite or a file.

## Measured reason and acceptance boundary

Read-only measurements on October 2 against API image
`sha-ef6b7667b0c362199e529b325712c5ee38293808` found:

- The public API container is limited to **750m CPU**, although Pegasus has four
  physical CPUs. Its current warm 16-layer `CityGeoService.catalog` took
  114–142 ms under cProfile; a cold process verified retained files in 9.35 s.
- Three independent Argon2 verifications of an isolated noncredential value took
  565–616 ms each. Three sequential public catalog requests took 686–822 ms to
  first byte. These are diagnostic samples, not an acceptance percentile.
- Two concurrent catalog/census requests, repeated twice, consumed 2.50 CPU
  seconds in 3.28 wall seconds and were throttled in 32 of 35 cgroup periods.
  Catalog requests took 1.38–1.43 s; census requests took 1.60–1.65 s.
- The two existing 40-request mixed LAN acceptance receipts remain failures:
  catalog p95 was 5.51 s and 5.92 s against 3 s. The smaller diagnostic did not
  reproduce that outlier and does not replace those receipts.

No CPU limit or threshold was raised. Pegasus deployment CPU limits total
4.25 cores before the bounded two-core geo refresh Job; limits are burst ceilings,
not reserved simultaneous capacity. R4 guarded reopen restored the Dagster daemon; enabled sensors follow the
retained activation receipt. Continuous scheduled-watch and batch crash acceptance
are separate requirements and are not established by these latency measurements. Deployment and rerunning the exact
mixed load plan were required to establish the improvement in the target
runtime. This change alone is not a production performance acceptance claim.

Local validation: the full P05 and API suites passed 632 tests with 10 existing skips;
37 focused proof/service-account tests passed after the final timestamp check.
Independent security review found no material blocker in the cache, current
service-account gates, or credential-expiry handling. Ruff, formatting and
package-boundary checks pass. These are local engineering checks only.

The R5 LAN release passed the identical mixed 40-request plan at concurrency two
with the browser closed and no changed resource limits or thresholds. Catalog
p95 was 754 ms versus the preceding 5,917 ms; readiness, census, facilities and
population also passed their original bounds. Census/facilities were slower
than that preceding sample, so this does not establish a general speedup.
The existing public viewer expired during cutover and correctly returned 401;
normal audited credential rotation restored access without changing verifier or
authorization behavior. Exact receipts are `load-post-r5.json` and
`public-reader-r5-secret-cleanup.json` under `artifacts/completion-20261002/`.
