# Direct to Cloudflare cutover

Cloudflare remains inactive until direct-mode acceptance passes. Cutover changes DNS, edge TLS/WAF/CDN policy, Nginx trusted proxy ranges, authenticated origin pulls, and origin certificates only. Set Cloudflare SSL to Full (strict), restrict the origin to current published Cloudflare ranges, and verify there is no bypass path.

The API route set, FastAPI code, Compose service topology, object layout, and frontend OpenAPI/client remain unchanged. Roll back by restoring direct Nginx config and DNS while preserving route and data contracts.
