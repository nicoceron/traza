import { Container, getContainer } from "@cloudflare/containers";

export interface Env {
  TRAZA_CONTAINER: DurableObjectNamespace<TrazaContainer>;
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

export class TrazaContainer extends Container<Env> {
  defaultPort = 3000;
  sleepAfter = "10m";
  enableInternet = true;

  override async fetch(request: Request): Promise<Response> {
    try {
      const state = await this.getState();
      if (state.status !== "healthy") {
        await this.startAndWaitForPorts(3000, {
          abort: request.signal,
          portReadyTimeoutMS: 60_000,
          instanceGetTimeoutMS: 30_000,
        });
      }
      return await super.fetch(withEdgeVisitorHeaders(request));
    } catch {
      return new Response(
        JSON.stringify({
          contract_version: "1.0",
          error: {
            code: "PREVIEW_CONTAINER_STARTING",
            safe_message: "Traza is waking up its preview container. Retry in a few seconds.",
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
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const container = getContainer(env.TRAZA_CONTAINER, "demo-v1");
    return container.fetch(request);
  },
};
