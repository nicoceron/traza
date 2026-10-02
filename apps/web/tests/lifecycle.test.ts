import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { consumeShareFragment, downloadSharedReport, exchangeShare, loadLifecycle, mutateLifecycle, recoverLifecyclePending, shareUrl, sharedViewSchema } from "../src/lifecycle";

const token = "s".repeat(43);
const shared = { title: "Isolated retained report", case_revision: 2, report_version: 1, artifacts: [{ kind: "pdf" as const, sha256: "a".repeat(64), size_bytes: 10 }], expires_at: "2099-01-01T00:00:00Z", offline_copy_notice: "Copies cannot be recalled." };
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
beforeEach(() => { const store = new Map<string, string>(); vi.stubGlobal("sessionStorage", { getItem: (key: string) => store.get(key) ?? null, setItem: (key: string, value: string) => store.set(key, value), removeItem: (key: string) => store.delete(key) }); vi.stubGlobal("window", { location: { protocol: "https:", origin: "https://workspace.test", pathname: "/shared", hash: `#share=${token}` }, history: { replaceState: vi.fn() } }); });
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });
it("clears fragment and exchanges the secret only in a POST body without bearer or CSRF inheritance", async () => {
  expect(consumeShareFragment()).toBe(token); expect(window.history.replaceState).toHaveBeenCalledWith(null, "", "/shared");
  const request = vi.fn(async () => json(shared)); vi.stubGlobal("fetch", request);
  expect(await exchangeShare(token)).toEqual(shared);
  const [url, init] = request.mock.calls[0]! as unknown as [string, RequestInit];
  expect(url).not.toContain(token); expect(init.body).toBe(JSON.stringify({ token }));
  expect(init.credentials).toBe("same-origin"); expect(init.redirect).toBe("error");
  expect(init.headers).toEqual({ "Content-Type": "application/json" });
  expect(shareUrl(token)).toBe(`https://workspace.test/shared#share=${token}`);
});
it("rejects insecure transmission, malformed fragments, and private fields in public views", async () => {
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  vi.stubGlobal("window", { location: { protocol: "http:", pathname: "/shared", hash: "#share=bad" }, history: { replaceState: vi.fn() } });
  expect(() => consumeShareFragment()).toThrow("SHARE_LINK_INVALID");
  await expect(exchangeShare(token)).rejects.toThrow("SHARE_HTTPS_REQUIRED"); expect(fetcher).not.toHaveBeenCalled();
  expect(() => sharedViewSchema.parse({ ...shared, tenant_id: "private-tenant" })).toThrow();
});
it("does not download mismatched bytes or request an artifact outside the grant", async () => {
  const fetcher = vi.fn(async () => new Response("changed")); vi.stubGlobal("fetch", fetcher);
  await expect(downloadSharedReport(shared, "html")).rejects.toThrow("SHARE_ARTIFACT_INVALID"); expect(fetcher).not.toHaveBeenCalled();
  await expect(downloadSharedReport(shared, "pdf")).rejects.toThrow("SHARE_ARTIFACT_INTEGRITY");
});
it("retries a lost mutation response with its original key and blocks a different pending command", async () => {
  const saved = { case_id: "case-a", tenant_id: "tenant-a", version: 1, access: "active", retain_until: null, reason: "", holds: [], holds_history_truncated: false, updated_by: null, updated_at: null };
  const fetcher = vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json(saved)).mockResolvedValueOnce(json(saved)); vi.stubGlobal("fetch", fetcher);
  const args = ["operator", "tenant-a", "author", "/v1/lifecycle/cases/case-a/holds", { expected_version: 0, reason: "Preserve evidence" }] as const;
  await expect(mutateLifecycle(...args)).rejects.toThrow("network");
  await expect(mutateLifecycle(...args.slice(0, 4) as [string,string,string,string], { expected_version: 0, reason: "Different command" })).rejects.toThrow("LIFECYCLE_RECONCILE_REQUIRED");
  expect(await mutateLifecycle(...args)).toEqual(saved);
  expect(fetcher.mock.calls[0]![1].headers["Idempotency-Key"]).toBe(fetcher.mock.calls[1]![1].headers["Idempotency-Key"]);
});
it("rejects a lifecycle response from another tenant", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => json({ case_id: "case-a", tenant_id: "tenant-b", version: 0, access: "active", retain_until: null, reason: "", holds: [], holds_history_truncated: false, updated_by: null, updated_at: null })));
  await expect(loadLifecycle("operator", "tenant-a", "case-a")).rejects.toThrow("LIFECYCLE_SCOPE_MISMATCH");
});

it("keeps an uncertain mutation marker when its successful HTTP response is invalid", async () => {
  const fetcher = vi.fn(async () => json({ unexpected: true })); vi.stubGlobal("fetch", fetcher);
  await expect(mutateLifecycle("operator", "tenant-a", "author", "/v1/lifecycle/cases/case-a/holds", { reason: "Preserve evidence" })).rejects.toThrow();
  expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).not.toBeNull();
});

it("revokes an older share using exact lookup, independent of the current list page", async () => {
  const saved = { ...shared, offline_copy_notice: undefined, share_id: "share-old", tenant_id: "tenant-a", case_id: "case-old", report_id: "report-old", audience: "Intended reviewer", rationale: "Completed review", created_by: "author", created_at: "2026-01-01T00:00:00Z", revoked_at: "2026-01-02T00:00:00Z" };
  delete saved.offline_copy_notice;
  const fetcher = vi.fn().mockResolvedValueOnce(json(saved)).mockResolvedValueOnce(json(saved)); vi.stubGlobal("fetch", fetcher);
  await mutateLifecycle("operator", "tenant-a", "author", "/v1/lifecycle/shares/share-old/revoke", { reason: "Completed review" });
  expect(new URL(fetcher.mock.calls[1]![0], "https://workspace.test").searchParams.get("path")).toBe("/v1/lifecycle/shares/share-old");
});
it("recovers only a committed actor operation and reopens its own case", async () => {
  const saved = { case_id: "case-original", tenant_id: "tenant-a", version: 1, access: "active", retain_until: null, reason: "", holds: [], holds_history_truncated: false, updated_by: null, updated_at: null };
  const fetcher = vi.fn().mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(json({ error: { code: "NOT_FOUND" } }, 404)).mockResolvedValueOnce(json(saved)).mockResolvedValueOnce(json(saved)); vi.stubGlobal("fetch", fetcher);
  await expect(mutateLifecycle("operator", "tenant-a", "author", "/v1/lifecycle/cases/case-original/holds", { reason: "Preserve evidence" })).rejects.toThrow();
  await expect(recoverLifecyclePending("operator", "tenant-a", "author")).rejects.toThrow("NOT_FOUND");
  expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).not.toBeNull();
  expect(await recoverLifecyclePending("operator", "tenant-a", "author")).toEqual({ case_id: "case-original" });
  expect(new URL(fetcher.mock.calls[3]![0], "https://workspace.test").searchParams.get("path")).toBe("/v1/lifecycle/cases/case-original");
  expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).toBeNull();
});

it("keeps a pending lifecycle request when its actor/token generation changes during receipt readback", async () => {
  const saved = { case_id: "case-a", tenant_id: "tenant-a", version: 1, access: "active", retain_until: null, reason: "", holds: [], holds_history_truncated: false, updated_by: null, updated_at: null };
  let active = true, calls = 0;
  vi.stubGlobal("fetch", vi.fn(async () => { if (++calls === 2) active = false; return json(saved); }));
  await expect(mutateLifecycle("operator", "tenant-a", "author", "/v1/lifecycle/cases/case-a/holds", { expected_version: 0, reason: "Preserve evidence" }, () => active)).rejects.toThrow("LIFECYCLE_REQUEST_SUPERSEDED");
  expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).not.toBeNull();
});

it("rejects a derived-share receipt bound to a different reviewed policy before clearing", async () => {
  const share = { ...shared, offline_copy_notice: undefined, share_id: "share-extract", tenant_id: "tenant-a", case_id: "case-a", report_id: "derived-a", audience: "Intended reviewer", rationale: "Completed review", created_by: "author", created_at: "2026-01-01T00:00:00Z", revoked_at: null, derivative: { derivative_sha256: "b".repeat(64), parent_input_sha256: "c".repeat(64), policy_sha256: "d".repeat(64), field_count: 1 } };
  delete share.offline_copy_notice;
  vi.stubGlobal("fetch", vi.fn(async () => json({ share, token })));
  await expect(mutateLifecycle("operator", "tenant-a", "author", "/v1/lifecycle/cases/case-a/shares", { report_id: "derived-a", expected_case_revision: 2, expected_report_version: 1, expected_derivative_sha256: "e".repeat(64), artifact_kinds: ["pdf"] })).rejects.toThrow("LIFECYCLE_SCOPE_MISMATCH");
  expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).not.toBeNull();
});

it("does not send or create a marker if the session changes during preflight hashing", async () => {
  let active = true;
  const digest = crypto.subtle.digest.bind(crypto.subtle);
  vi.spyOn(crypto.subtle, "digest").mockImplementationOnce(async (...args) => { active = false; return digest(...args); });
  const fetcher = vi.fn(); vi.stubGlobal("fetch", fetcher);
  await expect(mutateLifecycle("", "tenant-a", "author", "/v1/lifecycle/cases/case-a/holds", { reason: "Preserve evidence" }, () => active)).rejects.toThrow("LIFECYCLE_REQUEST_SUPERSEDED");
  expect(fetcher).not.toHaveBeenCalled(); expect(sessionStorage.getItem("cpdi-lifecycle-operation:tenant-a:author")).toBeNull();
});
