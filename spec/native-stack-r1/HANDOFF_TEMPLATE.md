# `<task-id>` handoff

| Field | Value |
|---|---|
| Status | `ready_for_review` / `blocked_contract` / `partial` |
| Package | `<package-id>` |
| Base commit | `<sha>` |
| Result commit | `<sha>` |
| Contract version | `<version>` |
| Public-interface hash | `<sha256>` |
| Interface-DTO hash | `<sha256>` |
| Package-registry hash | `<sha256>` |
| Package-surface-registry hash | `<sha256>` |
| Type-registry hash | `<sha256>` |
| Task-registry hash | `<sha256>` |

## Delivered

- Exact behavior and owned files delivered.

## Public surface

- Exported names/signatures/artifacts added or changed.
- State `none` when no public surface changed.

## Persistence and network effects

- Declared store/path/prefix/request behavior.
- State `none` when none.

## Verification

```text
<exact command> -> <exit code/result>
```

Verification artifact: `artifacts/verification/packages/<package-id>.json`
SHA-256: `<hash>`

## Fixtures

| Fixture | Purpose | SHA-256 |
|---|---|---|
| `<path>` | `<purpose>` | `<hash>` |

## Known limitations

- Explicit, bounded, and not hidden by skipped tests.

## Downstream unblock

- Exact packages/tasks that may now start.

## Contract proposals

- `none` or exact proposal paths.
