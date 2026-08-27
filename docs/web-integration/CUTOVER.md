# API edge cutover

Direct-to-Cloudflare cutover changes the DNS target and origin security; it does not change the frontend code path. Keep `NEXT_PUBLIC_CPDI_API_BASE_URL` on the same stable HTTPS API hostname. Cloudflare must use Full (strict), authenticated origin pulls, and an origin IP allowlist. The pinned OpenAPI snapshot, client methods, bearer boundary, route paths, and evidence links do not change.

Preview deployments remain pointed at preview/non-production API origins. Rollback restores direct DNS/origin routing without rebuilding the frontend or changing its schema contract.
