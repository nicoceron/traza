import { Container, ContainerProxy, getContainer } from "@cloudflare/containers";

export { ContainerProxy };

export interface Env {
  TRAZA_CONTAINER: DurableObjectNamespace<TrazaContainer>;
  TRAZA_STATE: R2Bucket;
  TRAZA_PUBLIC_BASE_URL?: string;
  CPDI_OIDC_ISSUER?: string;
  CPDI_OIDC_CLIENT_ID?: string;
  CPDI_OIDC_CLIENT_SECRET?: string;
  CPDI_OIDC_COOKIE_SECRET?: string;
  CPDI_CUSTOMER_PUBLIC_ORIGIN?: string;
}

const ALLOWED_R2_KEY =
  /^(state\/(?:app\.sqlite|runtime-secrets\.json)|work\/(?:object-store|tenant-documents)\.tar\.gz)$/;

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

function buildContainerEnv(env: Env): Record<string, string> {
  const vars: Record<string, string> = {
    TRAZA_PUBLIC_BASE_URL: env.TRAZA_PUBLIC_BASE_URL ?? "https://traza.nicocerond.workers.dev",
    TRAZA_R2_BRIDGE_URL: "http://traza-r2.internal",
  };
  const optionalKeys = [
    "CPDI_OIDC_ISSUER",
    "CPDI_OIDC_CLIENT_ID",
    "CPDI_OIDC_CLIENT_SECRET",
    "CPDI_OIDC_COOKIE_SECRET",
    "CPDI_CUSTOMER_PUBLIC_ORIGIN",
  ] as const;
  for (const key of optionalKeys) {
    const value = env[key];
    if (typeof value === "string" && value.trim()) {
      vars[key] = value.trim();
    }
  }
  return vars;
}

function unavailableResponse(code: string, safeMessage: string): Response {
  return new Response(
    JSON.stringify({
      contract_version: "1.0",
      error: {
        code,
        safe_message: safeMessage,
        retryable: true,
      },
    }),
    {
      status: 503,
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "Retry-After": "5",
      },
    },
  );
}

export class TrazaContainer extends Container<Env> {
  defaultPort = 3000;
  sleepAfter = "10m";
  enableInternet = true;

  constructor(ctx: ConstructorParameters<typeof Container<Env>>[0], env: Env) {
    super(ctx, env);
    this.envVars = buildContainerEnv(env);
  }

  override async fetch(request: Request): Promise<Response> {
    try {
      const state = await this.getState();
      if (!this.ctx.container?.running || state.status !== "healthy") {
        await this.startAndWaitForPorts(3000, {
          abort: request.signal,
          portReadyTimeoutMS: 60_000,
          instanceGetTimeoutMS: 30_000,
        });
      }
      return await super.fetch(withEdgeVisitorHeaders(request));
    } catch (err) {
      console.error("traza_container_fetch_error", {
        message: err instanceof Error ? err.message : String(err),
      });
      return unavailableResponse(
        "PREVIEW_CONTAINER_STARTING",
        "Traza is waking up its preview container. Retry in a few seconds.",
      );
    }
  }
}

// Assign via property [[Set]] rather than an ES2022 static class field so
// Container's `static set outboundByHost` registers the handler in ContainerProxy.
TrazaContainer.outboundByHost = {
  "traza-r2.internal": async (request: Request, env: Env): Promise<Response> => {
    try {
      const url = new URL(request.url);
      const key = url.pathname.replace(/^\/+/, "");
      if (!ALLOWED_R2_KEY.test(key)) {
        return new Response("Forbidden key", { status: 403 });
      }
      if (request.method === "GET") {
        const object = await env.TRAZA_STATE.get(key);
        if (!object) {
          return new Response("Not found", { status: 404 });
        }
        return new Response(object.body, {
          status: 200,
          headers: {
            "Content-Type": object.httpMetadata?.contentType ?? "application/octet-stream",
            "Cache-Control": "no-store",
            ETag: object.httpEtag,
          },
        });
      }
      if (request.method === "PUT") {
        const body = await request.arrayBuffer();
        const stored = await env.TRAZA_STATE.put(key, body, {
          httpMetadata: {
            contentType: request.headers.get("Content-Type") ?? "application/octet-stream",
          },
        });
        return new Response(
          JSON.stringify({ ok: true, key, size: body.byteLength, etag: stored?.httpEtag ?? "" }),
          {
            status: 200,
            headers: { "Content-Type": "application/json; charset=utf-8" },
          },
        );
      }
      return new Response("Method not allowed", { status: 405 });
    } catch (err) {
      console.error("traza_r2_bridge_error", {
        method: request.method,
        message: err instanceof Error ? err.message : String(err),
      });
      return unavailableResponse(
        "R2_BRIDGE_UNAVAILABLE",
        "Persistent storage is temporarily unavailable.",
      );
    }
  },
};

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    try {
      const container = getContainer(env.TRAZA_CONTAINER, "demo-v1");
      return await container.fetch(request);
    } catch (err) {
      console.error("traza_worker_fetch_error", {
        message: err instanceof Error ? err.message : String(err),
      });
      return unavailableResponse(
        "PREVIEW_CONTAINER_STARTING",
        "Traza is waking up its preview container. Retry in a few seconds.",
      );
    }
  },
};
