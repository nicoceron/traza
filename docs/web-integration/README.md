# CPDI web integration

The frozen R1 client contract remains `apps/web-contract/openapi-v1.json` and the typed boundary in `apps/web-contract/client`. The current API contract is `apps/web-contract/openapi-current.json`, byte-identical to `apps/api/openapi-current.json`. Tests preserve the frozen operations and schemas and allow only the additive decision, organization and opportunity route registries under `apps/api`. The opportunity extension includes authenticated private case writes and operation reconciliation; those routes are never public BFF capabilities. Browser-visible configuration is limited to `NEXT_PUBLIC_CPDI_API_BASE_URL` and `NEXT_PUBLIC_CPDI_RELEASE_ID`.

Regenerate the current producer and consumer snapshots with the existing side-effect-free exporter; never overwrite the frozen R1 snapshot:

```sh
uv run python -c 'from pathlib import Path; from cpdi_api import export_openapi, schema_app; export_openapi(schema_app(), Path("apps/api/openapi-current.json")); export_openapi(schema_app(), Path("apps/web-contract/openapi-current.json"))'
```

The release-bundle OpenAPI hash identifies the current producer snapshot. Historical release receipts and frozen snapshots are not rewritten. The `decision-reads/3` extension uses closed P20 catalog/result models and a discriminated aggregate-row union. The web consumer validates responses with Zod before display; unknown aggregate fields, wrong source/units, invalid counts and mismatched receipts fail closed. The three-metric DANE context retains the existing P01 metric/evidence representation plus projection provenance. See `agent_tasks/contract_changes/P20/decision-reads-v3.md`; this does not replace the frozen R1 client. API, web and BFF versions must be promoted together for v3 workflows.

Authentication at the API remains bearer-only. The public pilot uses a narrow BFF for health, redacted catalog GETs, and read-only public-organization search/detail/relationships: it has an exact route/query allowlist and a server-only `viewer` credential, while the browser receives neither that credential nor mutation access. Cases, queries, reports, metrics, reviewer actions and every mutation remain protected. The client accepts an optional analyst token provider and stores no token in `localStorage`, `sessionStorage`, IndexedDB, a URL, or a JavaScript-readable cookie. In production, obtain short-lived per-user access through a server-mediated session/BFF using Secure, HttpOnly, SameSite cookies, then keep the API bearer only in memory. Requests use `credentials: "omit"`; CSRF cookies are not an API credential.

Pagination uses opaque `next_cursor` values. Errors render only `safe_message`, `code`, and `trace_id`. Evidence links retain evidence/source revision identifiers. Report downloads validate HTTP status and return blob plus content headers. The OpenAPI contract has no SSE endpoint, so `agentStream` truthfully implements abortable, state-deduplicated polling of the frozen agent-status route instead of inventing an API.

Production Vercel origins may call only the production API allowlist. Approved previews call a preview/non-production API and never receive production mutation credentials. CORS credentials are disabled and the preflight allowlist is the exact P20 header/method set.
