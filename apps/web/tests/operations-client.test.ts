import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { operationsRequest } from "../src/operations-client";
import { capabilityIds } from "../src/source-capabilities";

beforeEach(() => vi.stubGlobal("window", { location: { origin: "http://localhost:4257" } }));
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it.each(capabilityIds)("transports exact capability detail, history and decision for %s", async capability => {
  const command = { action: "quarantine", reason: "Isolated client transport check" };
  const fetch = vi.fn(async (_url: string, _options: RequestInit) => new Response(JSON.stringify({ accepted: true }), { status: 200 }));
  vi.stubGlobal("fetch", fetch);
  const path = `/v1/source-operations/capabilities/${capability}`;
  await expect(operationsRequest("isolated-token", path)).resolves.toEqual({ accepted: true });
  await operationsRequest("isolated-token", `${path}/decisions?before=3&limit=2`);
  await operationsRequest("isolated-token", `${path}/decisions`, command, "isolated-key");
  expect(fetch).toHaveBeenCalledTimes(3);
  for (const [index, [url, options]] of fetch.mock.calls.entries()) {
    const target = new URL(url, window.location.origin);
    expect(target.pathname).toBe("/api/cpdi-private");
    expect(target.searchParams.get("path")).toBe(index === 0 ? path : `${path}/decisions`);
    expect(options.method).toBe(index === 2 ? "POST" : "GET");
    expect(options.cache).toBe("no-store");
  }
  expect(new URL(fetch.mock.calls[1][0], window.location.origin).searchParams.get("before")).toBe("3");
  expect(fetch.mock.calls[2][1].body).toBe(JSON.stringify(command));
  expect(new Headers(fetch.mock.calls[2][1].headers).get("Idempotency-Key")).toBe("isolated-key");
});

it.each(["geo:unknown", "geo:bogota-census-2018:extra", "bogota-census-2018", "arbitrary_source", "geo%3Abogota-census-2018"])("refuses undeclared capability %s before transport", async capability => {
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  await expect(operationsRequest("isolated-token", `/v1/source-operations/capabilities/${capability}`)).rejects.toThrow("PRIVATE_PATH_INVALID");
  expect(fetch).not.toHaveBeenCalled();
});

it("keeps duplicate and unknown query keys rejected on a declared geo capability", async () => {
  const fetch = vi.fn(); vi.stubGlobal("fetch", fetch);
  for (const query of ["limit=2&limit=3", "arbitrary=1"]) {
    await expect(operationsRequest("isolated-token", `/v1/source-operations/capabilities/geo:bogota-census-2018/decisions?${query}`)).rejects.toThrow("PRIVATE_QUERY_INVALID");
  }
  expect(fetch).not.toHaveBeenCalled();
});
