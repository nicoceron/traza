# Expired public reader rotation

The public BFF requires a server-only API credential with exactly the `viewer`
role (`ops/kubernetes/README.md`, "Web gateway"). The customer service-account UI issues a different,
scoped credential type; it does not replace this deployment credential.

`python -m ops.runtime.rotate_public_reader` is an explicit trusted-host operator
command. Run it under the authorized host access used for deployment, naming an
**existing**, current active tenant user who already has `api_client:create`.
The designated bootstrap administrator is valid if that authority still exists.
The command never creates an administrator, bootstraps a tenant, initializes
schemas, edits a credential row directly, or extends an expired credential.

Provide these explicit arguments:

- `--database`: the existing app-state SQLite file.
- `--pepper-file`: the existing process-private P05 pepper, unchanged.
- `--tenant` and `--operator`: the actual existing tenant and authorized user.
- `--predecessor`: the exact expired public-reader client ID.
- `--predecessor-token-file`: an owner-only regular `0600` file containing the
  exact currently mounted bearer, with no trailing newline. Never put it on the
  command line or print it. The ID must match the named predecessor.
- `--handoff-dir`: a new, absent directory beneath an operator-controlled private
  path. The helper creates it as `0700`; it refuses to overwrite it.
- `--request-key`: a fresh secret-free operator request identifier.

The predecessor must remain active/unrevoked, be expired, belong to the active
named tenant, have exactly the current viewer role and permissions in both
identity records, and not be a customer managed service account. Scope drift
refuses rotation; do not broaden the helper or change stored permissions to
make it pass. Under the P05 write lock, a prior successful rotation audit for
that predecessor prevents another issuance, even with a different handoff path.

One P05 transaction issues a new viewer for 30 days using `create_api_client`,
checks the normal bearer resolver, confirms the predecessor still rejects,
and appends a secret-free predecessor-to-replacement audit record. The normal
peppered password verifier and credential format are unchanged. The helper
fsyncs the new `public-reader.bearer` (`0600`) and `prepared.json` before database
commit, then writes `receipt.json` with `committed: true` afterward. Stdout holds
only receipt metadata. No token or pepper enters logs or receipts.

Only a completed, matching receipt is eligible for handoff. An interrupted
attempt can leave `intent.json`, `prepared.json`, or a secret without the final
receipt; **none proves commit**. Keep the original directory, inspect the exact
replacement and rotation audit in P05, and reconcile that attempt. Do not delete
it and blindly rerun. A recorded rotation with a lost/unusable secret requires
explicit authorized revocation/recovery; this command never redelivers secrets.

The deployment operator separately binds the secret to the receipt replacement,
verifies that the new bearer resolves with the intended read permissions, and
uses an exact UID/resourceVersion-tested update of the existing deployment
secret. Replace only the specifically reviewed web pod with UID/resourceVersion
preconditions so it rereads the environment; changing deployment specs is not
part of rotation. Verify the actual BFF and old credential rejection before
removing both temporary secret files. This helper neither patches Kubernetes nor
restarts services and makes no live acceptance claim. An expired predecessor
stays expired; it is not reactivated or copied to another role.

Isolated real-P05 tests cover scope/expiry/current-authority refusals,
concurrent one-time issuance, audit-chain verification, retained old rejection,
no schema/bootstrap calls, and rollback after audit or handoff failure.
