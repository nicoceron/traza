# Analyst console deployment

The `cpdi-analyst` Vercel project is deployed from the repository root so the
web application compiles against `apps/web-contract/client` instead of copying
or forking the API boundary. `.vercelignore` allowlists only those frontend
sources and this deployment configuration; data, release archives, Python
packages, local artifacts, secrets and node modules are not uploaded.

Link the repository root once:

```bash
vercel link --project cpdi-analyst --yes
```

Deploy only after the API has a reachable HTTPS origin and that exact Vercel
origin is present in `CORS_ALLOWED_ORIGINS`:

```bash
vercel deploy --prod --yes -A ops/vercel/analyst.json \
  --build-env NEXT_PUBLIC_CPDI_API_BASE_URL=https://<api-hostname> \
  --build-env NEXT_PUBLIC_CPDI_RELEASE_ID=sha-<release>
```

Do not run a root deployment without `-A ops/vercel/analyst.json`: Vercel can
otherwise publish the serverless function without the analyst static build.
After every deployment, verify the page and the public proxy independently:

```bash
curl --fail --silent --show-error https://cpdi-analyst.vercel.app/ >/dev/null
curl --fail --silent --show-error \
  'https://cpdi-analyst.vercel.app/api/cpdi-public?path=%2Fhealth%2Fready' \
  >/dev/null
```

Both build values are browser-visible identifiers, never credentials. Do not add
a bearer token, callback secret, tunnel token, data file or `.env.local` to the
frontend build.

The public console routes health, the four redacted catalog GET shapes, and
read-only organization search/detail/relationship GETs through
`api/cpdi-public.js`. The function accepts no mutations, rejects every path and
query parameter outside that exact allowlist, forwards no browser cookies or
authorization header, and injects a server-only viewer credential. Configure
`CPDI_UPSTREAM_API_BASE_URL` as a runtime value and
`CPDI_PUBLIC_READ_BEARER` as a Vercel sensitive environment variable. The
credential must have only the `viewer` role and must never use a `NEXT_PUBLIC_`
name. Entity mutations do not exist in this proxy; cases, queries, reports,
quality review, metrics and every mutation continue directly to the API and
require a real in-memory analyst token.

Every allowlisted request is an idempotent GET. The proxy uses at most two
upstream attempts, each capped at 20 seconds, and retries only a transport error
or an upstream 502/503/504/530 response. This is a bounded tolerance for the
temporary home tunnel, not an availability claim or a substitute for the named
tunnel below.

A Quick Tunnel URL is acceptable only for bounded public acceptance and requires
updating the runtime variable whenever that random URL changes. A stable release
uses a named tunnel and stable API hostname.
