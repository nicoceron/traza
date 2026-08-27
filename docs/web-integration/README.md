# CPDI web integration

The frontend consumes only `apps/web-contract/openapi-v1.json` and the typed boundary in `apps/web-contract/client`. Browser-visible configuration is limited to `NEXT_PUBLIC_CPDI_API_BASE_URL` and `NEXT_PUBLIC_CPDI_RELEASE_ID`.

Authentication is bearer-only. The client accepts a token provider and stores no token in `localStorage`, `sessionStorage`, IndexedDB, a URL, or a JavaScript-readable cookie. In production, obtain short-lived access through a server-mediated session/BFF using Secure, HttpOnly, SameSite cookies, then keep the API bearer only in memory. Requests use `credentials: "omit"`; CSRF cookies are not an API credential.

Pagination uses opaque `next_cursor` values. Errors render only `safe_message`, `code`, and `trace_id`. Evidence links retain evidence/source revision identifiers. Report downloads validate HTTP status and return blob plus content headers. The OpenAPI contract has no SSE endpoint, so `agentStream` truthfully implements abortable, state-deduplicated polling of the frozen agent-status route instead of inventing an API.

Production Vercel origins may call only the production API allowlist. Approved previews call a preview/non-production API and never receive production mutation credentials. CORS credentials are disabled and the preflight allowlist is the exact P20 header/method set.
