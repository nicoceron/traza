// Real TanStack Router resolution in memory, with the production search validator and guard.
import { createMemoryHistory, createRootRoute, createRoute, createRouter } from "@tanstack/react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { casesSearch, legacyCaseRedirect } from "../src/case-links";

// Client-mode resolution needs only the browser globals TanStack touches at startup.
beforeEach(() => { vi.stubGlobal("window", { addEventListener() {}, removeEventListener() {}, scrollTo() {}, location: { origin: "http://localhost", href: "http://localhost/" }, history: {} }); });
afterEach(() => { vi.unstubAllGlobals(); });
function router(entry: string) {
  const root = createRootRoute();
  const cases = createRoute({ getParentRoute: () => root, path: "/cases", validateSearch: casesSearch, beforeLoad: legacyCaseRedirect });
  const detail = createRoute({ getParentRoute: () => root, path: "/cases/$caseId" });
  const shortlist = createRoute({ getParentRoute: () => root, path: "/cases/$caseId/shortlist" });
  return createRouter({ routeTree: root.addChildren([cases, detail, shortlist]), history: createMemoryHistory({ initialEntries: [entry] }), isServer: false });
}

it("redirects an old /cases?case= bookmark to the stable case path with replace", async () => {
  const instance = router("/cases?case=case_00000001");
  await instance.load();
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(instance.state.location.pathname).toBe("/cases/case_00000001");
  expect(instance.state.location.search).toEqual({});
  expect(instance.history.length).toBe(1);
});

it("keeps the library for malformed bookmarks and preserves the login outcome", async () => {
  const malformed = router("/cases?case=%3Cscript%3E");
  await malformed.load();
  expect(malformed.state.location.pathname).toBe("/cases");
  const login = router("/cases?login=failed");
  await login.load();
  expect(login.state.location.pathname).toBe("/cases");
  expect(login.state.location.search).toEqual({ login: "failed" });
});

it("resolves the stable opportunity-independent shortlist deep link directly", async () => {
  const instance = router("/cases/case_00000001/shortlist");
  await instance.load();
  expect(instance.state.matches.at(-1)?.params).toEqual({ caseId: "case_00000001" });
});
