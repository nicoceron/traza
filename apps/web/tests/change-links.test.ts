import { createMemoryHistory, createRootRoute, createRoute, createRouter } from "@tanstack/react-router";
import { afterEach, expect, it, vi } from "vitest";
import { changeLink, changeRoutePath, validChangeAddress } from "../src/change-links";

afterEach(() => vi.unstubAllGlobals());
it("resolves a workspace-bound change URL directly and after reload without query state", async () => {
  vi.stubGlobal("window", { addEventListener() {}, removeEventListener() {}, scrollTo() {}, location: { origin: "http://localhost", href: "http://localhost/" }, history: {} });
  for (let reload = 0; reload < 2; reload++) {
    const root = createRootRoute(); const detail = createRoute({ getParentRoute: () => root, path: changeRoutePath });
    const router = createRouter({ routeTree: root.addChildren([detail]), history: createMemoryHistory({ initialEntries: ["/w/tenant-one/changes/change_abc"] }), isServer: false });
    await router.load();
    expect(router.state.matches.at(-1)?.params).toEqual({ workspaceId: "tenant-one", changeId: "change_abc" });
    expect(router.state.location.search).toEqual({});
  }
  expect(changeLink("tenant-one", "change_abc")).toEqual({ to: changeRoutePath, params: { workspaceId: "tenant-one", changeId: "change_abc" } });
});
it.each(["../other", "a/b", "<script>", "x".repeat(161), ""])("rejects malformed opaque address component %s", value => {
  expect(validChangeAddress(value, "change_abc")).toBe(false);
  expect(validChangeAddress("tenant-one", value)).toBe(false);
});
