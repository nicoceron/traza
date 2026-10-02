// Isolated service responses: no customer decisions or quotations are inserted.
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { readWorkReadiness } from "../src/workflow-readiness";

const work = { case_id: "isolated-case", revision: 2 };
const body = (revision: number) => ({ revision, approval_gaps: [], private_lists: [], quotes: { comparable: true, reasons: [], ranking: [{ evidence_id: "we-isolated", total: "20", unit_price: "2" }] } });
beforeEach(() => vi.stubGlobal("window", { location: { origin: "http://127.0.0.1:18080" } }));
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

it("returns readiness only for the exact displayed workflow revision", async () => {
  const fetcher = vi.fn(async (_url: string) => new Response(JSON.stringify(body(2)), { headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetcher);
  await expect(readWorkReadiness("isolated-token", work)).resolves.toEqual(body(2));
  expect(new URL(fetcher.mock.calls[0]![0], "http://127.0.0.1:18080").searchParams.get("path")).toBe("/v1/workflows/isolated-case/readiness");
});

it.each([1, 3])("rejects revision %i readiness instead of ranking the displayed revision 2", async revision => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body(revision)))));
  await expect(readWorkReadiness("isolated-token", work)).rejects.toThrow("WORK_READINESS_REVISION_MISMATCH");
});

it("rejects a legacy unbound response instead of showing an unverified approval state", async () => {
  const { revision, ...unbound } = body(2);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(unbound))));
  await expect(readWorkReadiness("isolated-token", work)).rejects.toThrow();
});
