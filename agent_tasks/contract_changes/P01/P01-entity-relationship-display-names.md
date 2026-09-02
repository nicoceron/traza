# Contract change `P01-entity-relationship-display-names`

| Field | Value |
|---|---|
| Requesting package/task | `P24` / LAN analyst-console integration |
| Current interface | `metrics` / `EntityReadService.relationships` |
| Current version/hash | `1.0` / `1eeb85d5a654d1c15c5d5a39220e9b588a4683a3ab406715019f0b117459a54a` |
| Normative file/section | `INTERFACE_DTOS.md` / `EntityRelationship` |
| Classification | `additive` |
| Status | `approved for integration` |

## Current limitation

The relationship response identifies both endpoints but omits their preferred
names. A consumer must issue one entity-detail request per endpoint or display
opaque IDs. The Company 360 journey currently has 174 distinct public
counterparties, so per-endpoint enrichment is both slower and more expensive
than the bounded relationship read that already authorizes those endpoints.

## Proposed contract

Add two nullable, defaulted fields to `EntityRelationship`:

```python
source_entity_name: str | None = None
target_entity_name: str | None = None
```

The lake-backed reader populates both fields only after the subject and opposite
endpoint pass the existing entity-type, review-state, revision and public
evidence checks. In-memory producers may leave both fields null.

## Affected producers and consumers

| Package | Effect | Required task |
|---|---|---|
| `P01` | Add optional fields and regenerate schema/fixtures | Contract integration |
| `P15` | Populate authorized preferred names in the lake read model | Reader implementation and tests |
| `P20` | Regenerate the additive OpenAPI response schema | API contract generation |
| `P24` | Consume names without per-entity fan-out | Web client and UI tests |
| `P25` | Verify compatibility and the live Company 360 journey | Release acceptance |

## Compatibility

- Existing payloads remain valid because both fields default to null.
- Existing producers need no immediate change.
- Consumers that understand the fields can avoid N additional entity requests.
- The change is additive under the same-major compatibility rule.

## Persistence and migration

None. The fields are read-model enrichment and are not added to the DuckLake
relationship table. Existing Gold snapshots remain readable. Rollback is an
image rollback before any consumer treats the optional fields as required.

## Security and privacy

The fields contain only already-authorized public preferred names. The reader
fails closed unless both the relationship evidence and opposite endpoint remain
visible to the request context. No identifiers, credentials, private evidence,
new network calls or tenant behavior are introduced.

## Derived registry impact

```text
TYPE_REGISTRY.json
PACKAGE_SURFACE_REGISTRY.json
SPEC_VALIDATION.json
contracts/jsonschema/EntityRelationship.json
apps/api/openapi-v1.json
apps/web-contract/openapi-v1.json
fixtures/contracts/*/EntityRelationship.json when generator output changes
```

`API_ROUTE_REGISTRY.json` is regenerated and expected to remain behaviorally
unchanged because the route, method, authorization and signature do not change.

## Approval and integration sequence

1. Record this same-major additive P01 contract decision.
2. Regenerate the specification registries and generated P01 module.
3. Regenerate schemas, fixtures and P20/P24 OpenAPI snapshots.
4. Verify the P15 producer and P24 consumer.
5. Run P25 integration and live K3s acceptance against one immutable release.
