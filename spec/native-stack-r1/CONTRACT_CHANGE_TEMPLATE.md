# Contract change `<change-id>`

| Field | Value |
|---|---|
| Requesting package/task | `<package-id>` / `<task-id>` |
| Current interface | `<interface-id>` |
| Current version/hash | `<version>` / `<hash>` |
| Normative file/section | `PUBLIC_INTERFACES.md` / `INTERFACE_DTOS.md` / core contract section |
| Classification | `additive` / `breaking` |
| Status | `proposed` |

## Current limitation

Describe the concrete producer/consumer case that cannot be implemented under the frozen contract.

## Proposed contract

Provide the exact model, field, signature, schema, error, or behavior change. Include nullability, defaults, validation, serialization, and error semantics.

## Affected producers and consumers

| Package | Effect | Required task |
|---|---|---|
| `<package-id>` | `<effect>` | `<task>` |

## Compatibility

- Existing fixture behavior.
- New fixture behavior.
- Same-major/additive proof or major-version requirement.

## Persistence and migration

- SQLite/DuckLake/Lance/object/API migration impact, or `none`.
- Backfill/rebuild/rollback behavior.

## Security and privacy

- Access, tenant, secret, personal-data, SQL, model-egress, and audit impact.

## Derived registry impact

List every required regeneration and expected owner:

```text
TYPE_REGISTRY.json
API_ROUTE_REGISTRY.json when HTTP changes
ORCHESTRATION_REGISTRY.json when Dagster changes
RUNTIME_REGISTRY.json when process/state/edge changes
PACKAGE_SURFACE_REGISTRY.json
TASK_REGISTRY.json when task scope/order changes
SPEC_VALIDATION.json
```

## Approval and integration sequence

1. P01 contract owner decision.
2. Relevant persistence/API/orchestration owner review.
3. Schema/fixture generation.
4. Producer implementation.
5. Consumer tasks in dependency order.
6. P25 integration and release evidence update.
