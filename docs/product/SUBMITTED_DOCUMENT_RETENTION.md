# Submitted document retention

This bounded R032/S18 workflow removes one submitted KYB document's managed object and private document text after an explicit retention review. It does not erase the submission, work or report snapshots, governance metadata, backups, old WAL pages or downloaded copies. No live deletion is part of implementation acceptance.

The existing generic document deletion command intentionally refuses submitted counterparty files. The case lifecycle plan has previously been review-only, so the stated path for those files could not execute. The new path uses the existing lifecycle authority, immutable document revisions and leased purge worker rather than introducing a second deletion queue.

A preview must bind the exact document revision and SHA-256, P03 object hash/size, submission receipt, lifecycle version/deadline, all applicable holds and retained linkage identities, and a bounded inventory of all document text versions. No private page, value, filename or attestation text is returned by retention preview. The command rechecks those bindings within the normal P05 write transaction and requires a restricted case, an explicitly set elapsed retention deadline (inclusive), an active authorized tenant actor and no active hold. A changed preview requires a new review and confirmation; authorization or transport failures never prove that a deletion did not commit.

Admission removes the current private text and records a deletion-pending revision, audit and actor/digest-bound operation receipt atomically. Physical object removal uses the existing P03 exact-object purge and P05 lease/retry path outside SQLite. Accepted text removal and confirmed object deletion are separate states. The initial receipt stays immutable; later processing revisions report actual object deletion. Admission is irreversible: a hold added after this transaction cannot restore the removed text or cancel its already-admitted exact-object purge. A stale worker cannot overwrite a newer lease or restore removed content. Current commercial interpretation is unavailable for restricted cases and remains unavailable after reopening when its exact document was removed.

Recovery requires the original operation receipt and exact authorized retained revision. The browser stores only an action/resource identifier, request digest and key, and retains uncertainty across response loss and session changes. Retention reads expose only the metadata required to manage the restricted document and cannot download or recover its private content.

A restore candidate must preserve every removal in an independently retained, explicitly pinned known-current purge inventory, including pending removal of text and completed object removal. Candidate-internal consistency cannot establish that the inventory is current. Inventory export reads only a healthy authorized source or sealed snapshot; restore verification must never open a failed live SQLite database. The existing permanent post-public-write rollback prohibition remains. Backup object copies and off-host erasure are outside this workflow and must not be represented as completed.

The lifecycle screen lists a finite page of document metadata and offers review, confirmation, original-command recovery and a separate fresh physical-deletion check. Its five `/v1/lifecycle/...` routes reject unknown queries, use current `case:lifecycle` authority and return `no-store` responses. This slice adds no migration and does not repurpose the review-only whole-case purge.

Export an inventory from a healthy authoritative state before considering a restoration, and retain its returned SHA-256 independently:

```bash
uv run python -m ops.kubernetes.snapshot_release.document_retention inventory \
  --database /absolute/healthy/app.sqlite \
  --output /absolute/retained/document-purges.json

uv run python -m ops.kubernetes.snapshot_release.document_retention verify-restore \
  --database /absolute/sealed-candidate/app.sqlite \
  --inventory /absolute/retained/document-purges.json \
  --expected-sha256 <independently-retained-sha256>
```

The paths and digest above are placeholders. Export exclusively creates a mode-0600 file and flushes it and its directory. Verification is read-only and requires exact admitted-removal bindings, with completed-removal evidence when the pinned inventory contains it. It does not install or reopen a database. A disaster restore without a known-current inventory remains operationally blocked; exporting a fresh inventory from an old candidate does not satisfy that requirement. Managed-object backup restoration must also preserve these removal receipts before any serving or processing resumes.

Local acceptance on 2026-10-02 passed 32 focused state/API/document/inventory tests and 605 operations tests (66 skipped, one deselected). The full web suite passed 607 tests (10 skipped), TypeScript and the production build. An independent review and 14-test rerun found no material retention-core blocker. Tests cover all retained text revisions, exact old submission and extraction hashes, inclusive expiry/holds, current actor revocation, stale previews, atomic audit rollback, purge failure/reclaimed leases, legacy serialization, and older-backup refusal.

The isolated browser used the actual API, P05, P03 filesystem object store and TLS-verified BFF. A concurrent normal lifecycle update invalidated the first preview. A second confirmed command committed, its reply was deliberately lost, and reload plus reauthentication recovered the original immutable admission. The object was absent, private text count was zero, the original submission hash was unchanged and only one retention operation existed. Fresh readback separately showed completed physical removal. Keyboard controls worked; at a 375 CSS-pixel viewport the document measured 375 pixels. Sign-out removed private content. The local listeners, tab, viewport override, temporary database, object files, credentials and certificates were removed. Secret-free evidence is under `artifacts/completion-20261002/document-retention-ui/receipt.json` and `retained-mobile.png` in the implementation worktree.

No customer or production deletion has been performed. This is engineering acceptance of the bounded workflow, not customer acceptance, legal approval of a retention period or proof of off-host erasure.
