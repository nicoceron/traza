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

Both values are browser-visible identifiers, never credentials. Do not add a
bearer token, callback secret, tunnel token, data file or `.env.local` to the
deployment. A Quick Tunnel URL is acceptable only for bounded public acceptance
and requires a redeployment whenever that random URL changes. A stable release
uses a named tunnel and stable API hostname.
