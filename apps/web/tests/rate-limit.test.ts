import { afterEach, describe, expect, it, vi } from "vitest";
import { CpdiApiError } from "../../web-contract/client/index.js";
import type { ErrorEnvelope } from "../../web-contract/client/types.js";
import { readState } from "../src/company-overview";
import { decisionRead } from "../src/decision-read";
import { geoRead, geoCatalogSchema } from "../src/geo-analytics";
import { publicJsonRead } from "../src/public-json";
import { createPilotFetch } from "../src/public-proxy";
import { RATE_LIMITED, RateLimitedError, rateLimitDetail, rateLimitMessage, retryAfterSeconds } from "../src/rate-limit";

// CEN-141: the edge (Traefik) answers 429 in plain text, the API with its JSON
// envelope; both say when to retry, and the visitor is told so in plain words.
const edgeLimit = (seconds = "7") => new Response("Too Many Requests", { status: 429, headers: { "Content-Type": "text/plain; charset=utf-8", "Retry-After": seconds } });
const apiLimit = () => new Response(JSON.stringify({ contract_version: "1.0", trace_id: "trace-test", error: { code: RATE_LIMITED, safe_message: "Too many requests. Try again in 43 seconds.", retryable: true, field: null, details: { retry_after_seconds: 43 } } }), { status: 429, headers: { "Content-Type": "application/json", "Retry-After": "43" } });

afterEach(() => { vi.unstubAllGlobals(); });

describe("rate-limit wording", () => {
  it("reads only delay-seconds from Retry-After", () => {
    expect(retryAfterSeconds("43")).toBe(43);
    expect(retryAfterSeconds(" 0 ")).toBe(1);
    for (const value of [null, undefined, "", "Wed, 21 Oct 2026 07:28:00 GMT", "1.5", "-3", "9999999"]) expect(retryAfterSeconds(value)).toBeNull();
  });

  it("tells the visitor when to try again", () => {
    expect(rateLimitMessage(43)).toBe("Demasiadas solicitudes desde tu conexión. Intenta de nuevo en 43 segundos.");
    expect(rateLimitMessage(1)).toBe("Demasiadas solicitudes desde tu conexión. Intenta de nuevo en 1 segundo.");
    expect(rateLimitMessage(null)).toBe("Demasiadas solicitudes desde tu conexión. Intenta de nuevo en unos segundos.");
  });

  it("recognises the API client's 429 and leaves other failures alone", () => {
    const envelope = { contract_version: "1.0", trace_id: "trace-test", error: { code: RATE_LIMITED, safe_message: "x", retryable: true, field: null, details: { retry_after_seconds: 12 } } } as unknown as ErrorEnvelope;
    expect(rateLimitDetail(new CpdiApiError(429, null, envelope))).toBe(rateLimitMessage(12));
    expect(rateLimitDetail(new CpdiApiError(429, null, null))).toBe(rateLimitMessage(null));
    expect(rateLimitDetail(new CpdiApiError(503, null, null))).toBeNull();
    expect(rateLimitDetail(new Error(RATE_LIMITED))).toBeNull();
  });
});

describe("rate-limited reads", () => {
  it.each([["edge", edgeLimit, 7], ["API", apiLimit, 43]] as const)("public JSON reads raise the %s delay", async (_name, answer, seconds) => {
    vi.stubGlobal("fetch", vi.fn(async () => answer()));
    const failure = await publicJsonRead("/v1/buyer-discovery", { stage: "open" }).catch(error => error);
    expect(failure).toBeInstanceOf(RateLimitedError);
    expect(failure.message).toBe(RATE_LIMITED);
    expect(rateLimitDetail(failure)).toBe(rateLimitMessage(seconds));
    // A company-profile section shows the same sentence instead of a bare code.
    expect(readState({ isFetching: false, isError: true, error: failure, data: undefined }, true)).toEqual({ status: "error", code: RATE_LIMITED, detail: rateLimitMessage(seconds) });
  });

  it("territory and geo reads put the delay in their message", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => edgeLimit("9")));
    await expect(decisionRead("/v1/decisions/crop-supply", { department: "05", year: "2024" })).rejects.toThrow(`${rateLimitMessage(9)} (RATE_LIMITED)`);
    await expect(geoRead({ view: "layers" }, geoCatalogSchema)).rejects.toThrow(rateLimitMessage(9));
  });

  it("the typed client sees the edge's plain-text 429 as the API's error envelope", async () => {
    const pilotFetch = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", (async () => edgeLimit("7")) as typeof fetch);
    const response = await pilotFetch("https://api.cpdi.test/v1/catalog/assets?query=DANE");
    expect(response.status).toBe(429);
    expect(response.headers.get("retry-after")).toBe("7");
    const envelope = await response.json() as ErrorEnvelope;
    expect(envelope.error).toMatchObject({ code: RATE_LIMITED, retryable: true, details: { retry_after_seconds: 7 } });
    expect(rateLimitDetail(new CpdiApiError(429, null, envelope))).toBe(rateLimitMessage(7));
    // The API's own JSON 429 passes through unchanged.
    const passthrough = createPilotFetch("https://api.cpdi.test", "https://analyst.cpdi.test", (async () => apiLimit()) as typeof fetch);
    expect(((await (await passthrough("https://api.cpdi.test/v1/catalog/assets")).json()) as ErrorEnvelope).error.safe_message).toBe("Too many requests. Try again in 43 seconds.");
  });
});
