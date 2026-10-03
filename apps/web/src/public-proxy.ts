import { edgeLimitAsEnvelope } from "./rate-limit";

const PUBLIC_GET_PATH = /^(?:\/health\/(?:live|startup|ready)|\/v1\/catalog\/(?:assets(?:\/.*)?|coverage)|\/v1\/entities(?:\/[^/]+(?:\/relationships)?)?|\/v1\/geographies(?:\/[^/]+\/profile)?)$/;

export function createPilotFetch(
  apiBaseUrl: string,
  browserOrigin: string,
  transport: typeof fetch = globalThis.fetch.bind(globalThis),
): typeof fetch {
  const apiOrigin = new URL(apiBaseUrl).origin;
  const proxyOrigin = new URL(browserOrigin).origin;
  return (async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const target = new URL(input instanceof Request ? input.url : String(input));
    const method = (init?.method ?? (input instanceof Request ? input.method : "GET")).toUpperCase();
    if (method !== "GET" || target.origin !== apiOrigin || !PUBLIC_GET_PATH.test(target.pathname)) {
      return transport(input, init);
    }
    const proxy = new URL("/api/cpdi-public", proxyOrigin);
    proxy.searchParams.set("path", target.pathname);
    for (const [key, value] of target.searchParams.entries()) proxy.searchParams.append(key, value);
    return edgeLimitAsEnvelope(await transport(proxy, {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      ...(init?.signal ? { signal: init.signal } : {}),
    }));
  }) as typeof fetch;
}
