import { describe, expect, it } from "vitest";
import { createPilotFetch } from "../src/public-proxy";

function recorder() {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const transport = async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: input instanceof Request ? input.url : String(input), ...(init ? { init } : {}) });
    return new Response("{}", { headers: { "Content-Type": "application/json" } });
  };
  return { calls, transport: transport as typeof fetch };
}

describe("public browser proxy", () => {
  it("routes public catalog GETs through same origin without credentials", async () => {
    const { calls, transport } = recorder();
    const pilotFetch = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", transport);
    await pilotFetch("https://api.cpdi.test/v1/catalog/assets?query=DANE&limit=3", {
      method: "GET",
      headers: { Authorization: "Bearer must-not-cross" },
    });
    const call = calls[0];
    expect(call).toBeDefined();
    const proxied = new URL(call!.url);
    expect(proxied.origin).toBe("https://analyst.cpdi.test");
    expect(proxied.pathname).toBe("/api/cpdi-public");
    expect(proxied.searchParams.get("path")).toBe("/v1/catalog/assets");
    expect(proxied.searchParams.get("query")).toBe("DANE");
    expect(new Headers(call!.init?.headers).has("Authorization")).toBe(false);
  });

  it("routes entity and geography reads through the proxy", async () => {
    const { calls, transport } = recorder();
    const pilotFetch = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", transport);
    await pilotFetch("https://api.cpdi.test/v1/entities?query=BUK&limit=20");
    await pilotFetch("https://api.cpdi.test/v1/entities/entity-001/relationships?direction=both");
    await pilotFetch("https://api.cpdi.test/v1/geographies/geo-05/profile");
    expect(calls.map((call) => new URL(call.url).searchParams.get("path"))).toEqual([
      "/v1/entities",
      "/v1/entities/entity-001/relationships",
      "/v1/geographies/geo-05/profile",
    ]);
  });

  it("does not proxy mutations or protected case reads", async () => {
    const { calls, transport } = recorder();
    const pilotFetch = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", transport);
    await pilotFetch("https://api.cpdi.test/v1/cases?query=ACME", { headers: { Authorization: "Bearer operator" } });
    await pilotFetch("https://api.cpdi.test/v1/catalog/assets", { method: "POST" });
    expect(calls[0]?.url).toBe("https://api.cpdi.test/v1/cases?query=ACME");
    expect(new Headers(calls[0]?.init?.headers).get("Authorization")).toBe("Bearer operator");
    expect(calls[1]?.init?.method).toBe("POST");
  });

  it("routes health checks without browser credentials", async () => {
    const { calls, transport } = recorder();
    const pilotFetch = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", transport);
    await pilotFetch("https://api.cpdi.test/health/ready", { headers: { Authorization: "Bearer must-not-cross" } });
    expect(new URL(calls[0]!.url).searchParams.get("path")).toBe("/health/ready");
    expect(new Headers(calls[0]!.init?.headers).has("Authorization")).toBe(false);
  });
});
