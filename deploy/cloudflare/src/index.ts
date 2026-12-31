import { assess, control, originFor, pulse, route } from "./continuity";
import { receive } from "./receiver";
import { maintainFiles, privateFile } from "./private-files";
export interface Env {
  ASSETS: Fetcher;
  TRAZA_STATE: R2Bucket;
  TRAZA_ORIGIN: Fetcher;
  TRAZA_STANDBY: Fetcher;
  TRAZA_METRICS?: AnalyticsEngineDataset;
  TRAZA_RECEIVER_KEY?: string;
  TRAZA_RECEIVER_QA_KEY?: string;
  TRAZA_CHECKPOINT_TOKEN?: string;
  TRAZA_PUBLIC_BASE_URL?: string;
  TRAZA_POLAR_ENVIRONMENT?: string;
  TRAZA_POLAR_ORGANIZATION?: string;
  TRAZA_POLAR_TOKEN?: string;
  TRAZA_POLAR_PRODUCT?: string;
  TRAZA_POLAR_WEBHOOK?: string;
  CPDI_OIDC_ISSUER?: string;
  CPDI_OIDC_CLIENT_ID?: string;
  CPDI_OIDC_CLIENT_SECRET?: string;
  CPDI_OIDC_COOKIE_SECRET?: string;
  CPDI_CUSTOMER_PUBLIC_ORIGIN?: string;
}

const CHECKPOINT = "state/checkpoint-v2.zip";
const HSTS_HEADER = "max-age=63072000; includeSubDomains; preload";
const DEFAULT_CSP =
  "default-src 'self'; connect-src 'self' https://tile.openstreetmap.org; " +
  "img-src 'self' data: https://tile.openstreetmap.org; style-src 'self' 'unsafe-inline'; " +
  "script-src 'self'; worker-src 'self' blob:; font-src 'self' data:; object-src 'none'; " +
  "base-uri 'none'; form-action 'self'; frame-ancestors 'none'";
const PUBLIC_EDGE_CACHE_CONTROL =
  "public, max-age=60, s-maxage=1800, stale-while-revalidate=86400, stale-if-error=86400";
const PUBLIC_CDN_CACHE_CONTROL =
  "public, max-age=1800, stale-while-revalidate=86400, stale-if-error=86400";
const BOUNDARIES_CACHE_CONTROL =
  "public, max-age=86400, s-maxage=86400, stale-while-revalidate=604800, stale-if-error=604800";
const BOUNDARIES_CDN_CACHE_CONTROL =
  "public, max-age=86400, stale-while-revalidate=604800, stale-if-error=604800";

const actions = [
  "home_open", "buyers_open", "suppliers_open", "screening_open", "markets_open", "map_open", "sources_open", "subscription_open",
  "buyer_submit", "buyer_results", "buyer_empty", "buyer_error", "buyer_export", "supplier_submit", "screening_submit", "checkout_redirect"
] as const;
type Action = typeof actions[number];
type MetricKind = "api" | "page" | "internal" | "cron" | "activity";
type RouteBucket =
  | Action
  | "secop_buyers"
  | "company_directory"
  | "ofac_screening"
  | "geo_16_layers"
  | "dane_surveys_decisions"
  | "documents_clamav"
  | "watches_dagster"
  | "kyb_admin"
  | "static_or_other";

const BOT_UA_RE =
  /bot|crawler|spider|slurp|bingpreview|facebookexternalhit|whatsapp|telegrambot|discordbot|curl|wget|python-requests|httpx|go-http-client|headlesschrome|lighthouse|pingdom|uptimerobot|datadog|monitoring/i;

function effectivePath(url: URL): string {
  if (
    url.pathname === "/api/cpdi-public" ||
    url.pathname === "/api/cpdi-private" ||
    url.pathname === "/api/cpdi-counterparty"
  ) {
    return url.searchParams.get("path") || url.pathname;
  }
  return url.pathname;
}

function routeBucket(pathname: string): RouteBucket {
  const p = pathname.toLowerCase();
  if (p.startsWith("/api/origin/")) return "static_or_other";
  if (/^\/(v1\/(buyer-|market-answerability|cases\/from-opportunity)|customers\b|consulta\b)|\/(opportunity|procurement)$/.test(p))
    return "secop_buyers";
  if (/^\/(v1\/(organizations\/screening|screening-)|screening\b)|\/screening$/.test(p))
    return "ofac_screening";
  if (/^\/(v1\/(organizations|entities)|suppliers\b)|\/directory$/.test(p))
    return "company_directory";
  if (/^\/(api\/(cpdi-geo|dane-department-boundaries)|v1\/geo(-|\/|$)|geo\b)/.test(p))
    return "geo_16_layers";
  if (/^\/(v1\/(survey|decisions|geographies|profile-briefs|territory-briefs|consumer-briefs|published-consumer-briefs|catalog|ontology)|markets\b|sources\b)/.test(p))
    return "dane_surveys_decisions";
  if (/^\/v1\/(document|extractions|lifecycle\/document)|\/documents(\/|$)/.test(p))
    return "documents_clamav";
  if (/^\/(v1\/(watches|batches|portfolios|changes|repeat-operations|unfinished-work|webhooks)|api\/delivery\/inbox|work\b|changes\b)/.test(p))
    return "watches_dagster";
  if (/^\/(api\/cpdi-counterparty|v1\/(kyb|submissions|ownership|review-queue|polic|lifecycle|private-list|identity|service-account|source-operation|source-generation|meaning-review|usage|support|feedback|workflow|case|investigation|scenario|report|shared|draft|workspace)|(kyb-templates|submit|review-queue|policies|lifecycle|lists|identity|integrations|team|usage|support|source-operations|meaning-review|investigations|scenarios|cases|drafts|shared)\b)/.test(p))
    return "kyb_admin";
  return "static_or_other";
}

function requestKind(url: URL): MetricKind {
  if (url.pathname.startsWith("/api/origin/")) return "internal";
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/v1/") || url.pathname === "/healthz") {
    return "api";
  }
  return "page";
}

function isPollPath(pathname: string, method: string): boolean {
  return (method === "GET" || method === "HEAD") &&
    (pathname === "/health/ready" || pathname === "/v1/auth/plan");
}

function isBotRequest(request: Request): boolean {
  const ua = request.headers.get("User-Agent");
  return !ua || BOT_UA_RE.test(ua);
}

function writeMetric(
  env: Env,
  metric: {
    kind: MetricKind;
    bucket: RouteBucket;
    status: number;
    statusLabel: string;
    isPoll: boolean;
    isBot: boolean;
    retries: number;
    durationMs: number;
  },
): void {
  try {
    env.TRAZA_METRICS?.writeDataPoint({
      indexes: [metric.kind],
      blobs: [
        metric.kind,
        metric.bucket,
        metric.statusLabel,
        metric.isPoll ? "1" : "0",
        metric.isBot ? "1" : "0",
      ],
      doubles: [metric.status, metric.retries, metric.durationMs],
    });
  } catch {
    // Metrics must never break traffic or scheduled execution.
  }
}

function withSecurityHeaders(response: Response, extra?: Record<string, string>): Response {
  const headers = new Headers(response.headers);
  const isVectorTile = (headers.get("Content-Type") ?? "").startsWith(
    "application/vnd.mapbox-vector-tile",
  );
  if (!isVectorTile) {
    // Worker fetch() decodes origin Content-Encoding on read; let the edge re-encode cleanly.
    headers.delete("Content-Encoding");
    headers.delete("Content-Length");
  }
  headers.set("Strict-Transport-Security", HSTS_HEADER);
  const existingCsp = headers.get("Content-Security-Policy");
  if (!existingCsp) {
    headers.set("Content-Security-Policy", DEFAULT_CSP);
  } else if (existingCsp.includes("https://api.cpdi.internal")) {
    headers.set(
      "Content-Security-Policy",
      existingCsp.replace(/\s*https:\/\/api\.cpdi\.internal\b/g, ""),
    );
  }
  if (!headers.has("X-Content-Type-Options")) headers.set("X-Content-Type-Options", "nosniff");
  if (!headers.has("X-Frame-Options")) headers.set("X-Frame-Options", "DENY");
  if (!headers.has("Referrer-Policy")) headers.set("Referrer-Policy", "no-referrer");
  if (!headers.has("Permissions-Policy")) {
    headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()");
  }
  if (extra) {
    for (const [k, v] of Object.entries(extra)) headers.set(k, v);
  }
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

function withNoStoreSecurityHeaders(response: Response, extra?: Record<string, string>): Response {
  return withSecurityHeaders(response, {
    "Cache-Control": "private, no-store",
    "CDN-Cache-Control": "no-store",
    ...extra,
  });
}

function isAllowlistedPublicApi(request: Request, url: URL): boolean {
  if (request.method !== "GET" && request.method !== "HEAD") return false;
  if (url.pathname === "/api/cpdi-public") {
    const rawPath = url.searchParams.get("path") ?? "";
    // A partial screening is a valid HTTP 200. Only the origin can tell when
    // a verified list snapshot is reusable and when to retry a failed source.
    // Paging and saving require the exact snapshot retained by the active API.
    // A cached first page can outlive that host after a failover or restart.
    return Boolean(rawPath) && rawPath !== "/v1/buyer-discovery" && rawPath !== "/v1/buyer-preview" && !rawPath.startsWith("/health/") &&
      !rawPath.startsWith("/v1/organizations/");
  }
  if (url.pathname === "/api/cpdi-geo") {
    const view = url.searchParams.get("view") ?? "catalog";
    return view === "catalog" || view === "manifest";
  }
  return false;
}

function hasDirective(header: string | null, directive: string): boolean {
  if (!header) return false;
  return header
    .toLowerCase()
    .split(",")
    .some((part) => part.trim().split("=")[0].trim() === directive);
}

function isCacheablePublicUpstream(upstream: Response): boolean {
  if (upstream.status !== 200 || upstream.headers.has("Set-Cookie")) return false;
  const cc = upstream.headers.get("Cache-Control");
  const cdnCc = upstream.headers.get("CDN-Cache-Control");
  if (
    hasDirective(cc, "no-store") ||
    hasDirective(cc, "private") ||
    hasDirective(cdnCc, "no-store") ||
    hasDirective(cdnCc, "private")
  ) {
    return false;
  }
  return hasDirective(cc, "public");
}

function withEdgeVisitorHeaders(request: Request): Request {
  const headers = new Headers(request.headers);
  const visitorIp = headers.get("CF-Connecting-IP")?.trim();
  // Discard any client-supplied X-Forwarded-For and stamp the edge-verified IP so
  // the container's rate limiter isolates each real visitor instead of the bridge IP.
  headers.delete("X-Forwarded-For");
  if (visitorIp) {
    headers.set("X-Forwarded-For", visitorIp);
  }
  return new Request(request, { headers });
}

async function checkpoint(request: Request, env: Env): Promise<Response> {
  const key = CHECKPOINT;
  if (request.method === "GET") {
    const object = await env.TRAZA_STATE.get(key);
    if (!object) {
      return new Response("Not found", { status: 404 });
    }
    return new Response(object.body, {
      status: 200,
      headers: {
        "Content-Type": object.httpMetadata?.contentType ?? "application/octet-stream",
        "Cache-Control": "private, no-store",
        "CDN-Cache-Control": "no-store",
        ETag: object.httpEtag,
      },
    });
  }
  if (request.method === "PUT") {
    if (!request.body) return new Response("Missing checkpoint", { status: 400 });
    const match = request.headers.get("if-match")?.replace(/^"|"$/g, "");
    if (!match && request.headers.get("if-none-match") !== "*") {
      return new Response("Missing checkpoint precondition", { status: 428 });
    }
    const stored = await env.TRAZA_STATE.put(key, request.body, {
      onlyIf: match ? { etagMatches: match } : { etagDoesNotMatch: "*" },
      httpMetadata: {
        contentType: request.headers.get("Content-Type") ?? "application/octet-stream",
      },
    });
    if (!stored) return new Response("State changed", { status: 412 });
    return new Response("OK", {
      headers: {
        "Cache-Control": "private, no-store",
        "CDN-Cache-Control": "no-store",
        ETag: stored.httpEtag,
      },
    });
  }
  return new Response("Method not allowed", { status: 405 });
}

// The supervisor can publish immutable files and conditionally replace the live index.
// Daily recovery copies have no origin-facing route.
function authorizedSupervisor(request: Request, env: Env): boolean {
  const token = env.TRAZA_CHECKPOINT_TOKEN;
  if (!token || token.length < 64) return false;
  const encoder = new TextEncoder();
  const expected = encoder.encode(`Bearer ${token}`);
  const actual = encoder.encode(request.headers.get("Authorization") ?? "");
  return actual.byteLength === expected.byteLength && crypto.subtle.timingSafeEqual(actual, expected);
}

// A missed 07:15 UTC tick is retried on the next run. Never overwrite a
// verified daily archive twice or publish the origin-facing checkpoint key.
async function rotateCheckpoint(env: Env, time: number): Promise<string> {
  const day = new Date(time - (7 * 60 + 15) * 60_000);
  const date = day.toISOString().slice(0, 10);
  const key = `recovery/day-${day.getUTCDay()}.zip`;
  const existing = await env.TRAZA_STATE.head(key);
  if (existing?.customMetadata?.date === date && existing.size > 0
      && existing.etag === existing.customMetadata.sourceETag) return key;
  const source = await env.TRAZA_STATE.get(CHECKPOINT);
  if (!source?.size) throw new Error("TRAZA_CHECKPOINT_MISSING");
  const backup = await env.TRAZA_STATE.put(key, source.body, {
    onlyIf: existing ? { etagMatches: existing.etag } : { etagDoesNotMatch: "*" },
    httpMetadata: { contentType: "application/zip" },
    customMetadata: { date, sourceETag: source.etag, checkpointTime: source.uploaded.toISOString() },
  });
  if (!backup || backup.size !== source.size || backup.etag !== source.etag) {
    throw new Error("TRAZA_RECOVERY_COPY_FAILED");
  }
  return key;
}

async function checkOrigin(origin: Fetcher, timeout = 15000): Promise<void> {
  const response = await origin.fetch(
    "http://traza.nicocerond.workers.dev/api/cpdi-public?path=%2Fhealth%2Fready",
    { redirect: "manual", signal: AbortSignal.timeout(timeout) },
  );
  // Throttling a probe proves reachability but says nothing about readiness.
  // Preserve the monitor error without promoting on a quota response.
  if (timeout < 15000 && response.status === 429) {
    await response.body?.cancel();
    return;
  }
  if (!response.ok || (await response.json<{ ready?: boolean }>()).ready !== true) {
    throw new Error("TRAZA_ORIGIN_UNAVAILABLE");
  }
}

// During a switch only these read-only bootstrap operations can safely wait
// and try again. Never replay checkout, login, callback or mutation traffic.
async function forward(
  env: Env,
  request: Request,
  url: URL,
  stats: { retries: number },
): Promise<Response> {
  const {role} = await route(env);
  const path = url.searchParams.get("path");
  const bootstrap = request.method === "GET" && (
    url.pathname === "/healthz" ||
    (url.pathname === "/api/cpdi-public" && path === "/health/ready") ||
    (url.pathname === "/api/cpdi-private" &&
      ["/v1/auth/config", "/v1/auth/plan", "/v1/auth/session"].includes(path ?? ""))
  );
  if (!bootstrap) return originFor(env, role.active).fetch(request, {redirect: "manual"});

  // Include the elected origin's final restore and database initialization.
  // Space attempts out so a burst of open tabs doesn't saturate the tunnel.
  const deadline = Date.now() + 32000;
  let target = role;
  for (let attempt = 0; attempt < 18; attempt++) {
    const remaining = deadline - Date.now();
    if (remaining <= 0) break;
    stats.retries = attempt;
    const response = await originFor(env, target.active).fetch(new Request(request), {
      redirect: "manual", signal: AbortSignal.timeout(Math.min(3000, remaining)),
    }).catch(() => null);
    if (response && ![502,503,504,521,522,523,524,530].includes(response.status)) return response;
    await response?.body?.cancel();
    if (request.signal.aborted) break;
    const delay = Math.min(2000, 500 * (attempt + 1), deadline - Date.now());
    if (delay <= 0 || attempt === 17) break;
    await new Promise(resolve => setTimeout(resolve, delay));
    target = (await route(env)).role;
  }
  throw new Error("TRAZA_BOOTSTRAP_UNAVAILABLE");
}

function optedOut(request: Request) {
  return request.headers.get("Sec-GPC") === "1" || /^(?:1|yes)$/i.test(request.headers.get("DNT") || "");
}

// First-party, bodyless requests end at the edge. Never call the origin or
// attach client information to a data point. Reject unknown traffic here too.
function activityResponse(req: Request, url: URL, env: Env): Response {
  const action = url.pathname.slice("/api/measure/".length);
  const empty = (status: number) => new Response(null,{status,headers:{"Cache-Control":"no-store"}});
  if (req.method !== "POST" || url.search || !actions.some(a => a === action)) return empty(404);
  if (req.headers.get("Origin") !== url.origin || req.headers.get("X-Traza-Event") !== "1" ||
      req.headers.has("cookie") || req.headers.has("authorization") ||
      (req.body !== null && req.headers.get("content-length") !== "0") ||
      ![null, "same-origin"].includes(req.headers.get("Sec-Fetch-Site"))) return empty(403);
  if (!optedOut(req) && !isBotRequest(req)) {
    writeMetric(env, { kind: "activity", bucket: action as Action, status:204, statusLabel:"204",
      isPoll:false, isBot:false, retries:0, durationMs:0 });
  }
  return empty(204);
}

async function handleFetch(
  request: Request,
  env: Env,
  ctx: ExecutionContext,
  url: URL,
  stats: { retries: number },
): Promise<Response> {
  if (
    url.pathname === "/api/dane-department-boundaries" &&
    (request.method === "GET" || request.method === "HEAD")
  ) {
    // Serve pre-built hash-verified 33-department GeoJSON straight from Cloudflare ASSETS.
    const assetUrl = new URL("/data/colombia-departments-igac-2024.geojson", url.origin);
    const asset = await env.ASSETS.fetch(new Request(assetUrl, { method: request.method }));
    if (asset.ok) {
      return withSecurityHeaders(asset, {
        "Content-Type": "application/geo+json; charset=utf-8",
        "Cache-Control": BOUNDARIES_CACHE_CONTROL,
        "CDN-Cache-Control": BOUNDARIES_CDN_CACHE_CONTROL,
      });
    }
  }
  if (url.pathname === "/suscripcion") {
    // Polar appends a portal credential. Traza uses its own session and
    // checks entitlements with Polar, so drop it before loading any assets.
    if (url.searchParams.has("customer_session_token")) {
      const status = url.searchParams.get("retorno") === "1" ? "?retorno=1" : "";
      return withNoStoreSecurityHeaders(
        new Response(null, {
          status: 303,
          headers: {
            Location: "/suscripcion" + status,
          },
        }),
      );
    }
    return withNoStoreSecurityHeaders(await env.ASSETS.fetch(request));
  }
  if (url.pathname === "/api/delivery/inbox") {
    return withNoStoreSecurityHeaders(await receive(env, request));
  }
  if (url.pathname.startsWith("/api/origin/")) {
    if (!authorizedSupervisor(request, env)) {
      return new Response(null, {
        status: 404,
        headers: { "Cache-Control": "private, no-store", "CDN-Cache-Control": "no-store" },
      });
    }
    try {
      const key = url.pathname.slice("/api/origin/".length);
      const state = await route(env);
      if (key === "pulse") {
        return withNoStoreSecurityHeaders(
          await pulse(env, request, state, (origin) => checkOrigin(origin, 2500)),
        );
      }
      const result = await control(env, request, key, state);
      if (key === "ready" && result?.status === 204) {
        // The edge checks the origin itself. A delayed cron update must not disable recovery.
        const started = Date.now();
        ctx.waitUntil(
          checkOrigin(originFor(env, state.role.active)).then(
            () => assess(env, state, true, started),
            () => assess(env, state, false, started),
          ),
        );
      }
      if (result) return withNoStoreSecurityHeaders(result);
      return await (key === CHECKPOINT
        ? checkpoint(request, env)
        : privateFile(env.TRAZA_STATE, request, key));
    } catch (err) {
      console.error("traza_r2_bridge_error", {
        method: request.method,
        message: err instanceof Error ? err.message : String(err),
      });
      return withNoStoreSecurityHeaders(
        Response.json(
          {
            contract_version: "1.0",
            error: {
              code: "R2_BRIDGE_UNAVAILABLE",
              safe_message: "Persistent storage is temporarily unavailable.",
              retryable: true,
            },
          },
          { status: 503, headers: { "Retry-After": "5" } },
        ),
      );
    }
  }
  const allowlistedPublic = isAllowlistedPublicApi(request, url);
  const originUrl = new URL(url.toString());
  originUrl.protocol = "http:"; // encrypted tunnel terminates beside the loopback listener
  // Only the elected origin receives traffic.
  const origin = withEdgeVisitorHeaders(new Request(originUrl, request));
  try {
    const upstream = await forward(env, origin, url, stats);
    if (allowlistedPublic && isCacheablePublicUpstream(upstream)) {
      return withSecurityHeaders(upstream, {
        "Cache-Control": PUBLIC_EDGE_CACHE_CONTROL,
        "CDN-Cache-Control": PUBLIC_CDN_CACHE_CONTROL,
      });
    }
    return withNoStoreSecurityHeaders(upstream);
  } catch (err) {
    console.error("traza_worker_fetch_error", {
      message: err instanceof Error ? err.message : String(err),
    });
    return withNoStoreSecurityHeaders(
      Response.json(
        {
          contract_version: "1.0",
          error: {
            code: "TRAZA_ORIGIN_UNAVAILABLE",
            safe_message: "Traza no está disponible. Vuelve a intentarlo en unos segundos.",
            retryable: true,
          },
        },
        { status: 503, headers: { "Retry-After": "5" } },
      ),
    );
  }
}

export default {
  async scheduled(event: ScheduledController, env: Env) {
    const started = Date.now();
    const failures: string[] = [];
    let failed = false;
    try {
      const state = await route(env);
      const [origin, backup] = await Promise.allSettled([
        checkOrigin(originFor(env, state.role.active)), rotateCheckpoint(env, event.scheduledTime),
      ]);
      const status = await assess(env, state, origin.status === "fulfilled", event.scheduledTime);
      if (!status.peerReady && event.scheduledTime - state.role.since > 300000) {
        failures.push("standby");
      }
      if (origin.status === "rejected") failures.push("origin");
      if (backup.status === "rejected") failures.push("backup");
      const time = event.scheduledTime;
      if (backup.status === "fulfilled") {
        try {
          const last = await env.TRAZA_STATE.head("ops/files.json");
          if (!last || time - last.uploaded.getTime() >= 23 * 3600000) {
            await maintainFiles(env.TRAZA_STATE, CHECKPOINT, time);
          }
        } catch {
          failures.push("files");
        }
      }
      // Private operational state only. Keep the last failure even after recovery.
      const report = JSON.stringify({
        checkedAt: event.scheduledTime, failures, ...status,
        archive: backup.status === "fulfilled" ? backup.value : null,
      });
      await env.TRAZA_STATE.put("ops/latest.json", report);
      if (failures.length) {
        failed = true;
        await env.TRAZA_STATE.put("ops/last-failure.json", report);
        throw new Error("TRAZA_CHECK_FAILED " + failures.join(","));
      }
    } catch (err) {
      failed = true;
      throw err;
    } finally {
      writeMetric(env, {
        kind: "cron",
        bucket: "static_or_other",
        status: failed ? 503 : 200,
        statusLabel: failed
          ? (failures.length ? `fail:${failures.join(",")}` : "fail:exception")
          : "ok",
        isPoll: false,
        isBot: false,
        retries: failures.length,
        durationMs: Date.now() - started,
      });
    }
  },
  async fetch(request: Request, env: Env, ctx: ExecutionContext): Promise<Response> {
    const started = Date.now();
    const url = new URL(request.url);
    if (url.pathname.startsWith("/api/measure/")) return activityResponse(request,url,env);
    const stats = { retries: 0 };
    let status = 500;
    try {
      const response = await handleFetch(request, env, ctx, url, stats);
      status = response.status;
      return response;
    } finally {
      const target = effectivePath(url);
      if (!optedOut(request)) writeMetric(env, {
        kind: requestKind(url),
        bucket: routeBucket(target),
        status,
        statusLabel: String(status),
        isPoll: isPollPath(target, request.method),
        isBot: isBotRequest(request),
        retries: stats.retries,
        durationMs: Date.now() - started,
      });
    }
  },
};
