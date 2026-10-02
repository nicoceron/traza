// Session-key boundaries are rendered from the actual route/workspace components.
import { beforeEach, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
const location = vi.hoisted(() => ({ search: {} as Record<string, unknown> }));
vi.mock("@tanstack/react-router", () => ({ useSearch: () => location.search, Link: () => null }));
const workspace = vi.hoisted(() => ({ session: null as null | { token: string; expiresAt?: string; principal: { tenant_id: string; principal_id: string; permissions: string[] } } }));
vi.mock("../src/components/PrivateWorkspace", () => ({
  usePrivateWorkspace: () => workspace,
  PrivateWorkspaceAccess: () => null,
}));
import { WorkflowWorkspace } from "../src/components/WorkflowWorkspace";
import { ScenariosScreen } from "../src/screens/ScenariosScreen";

function editorKey(element: ReactElement): string | null {
  const children = (element.props as { children: (ReactElement | null)[] }).children;
  return children.at(-1)?.key ?? null;
}
beforeEach(() => { location.search = {}; workspace.session = { token: "isolated-credential-one", principal: { tenant_id: "tenant-test", principal_id: "actor-test", permissions: ["case:read", "case:write"] } }; });
it.each(["workflow", "scenario"])("remounts the %s editor on token, cookie session expiry, or permissions change", route => {
  const render = () => route === "workflow" ? WorkflowWorkspace({ caseId: "case-test" }) : ScenariosScreen();
  const original = editorKey(render());
  workspace.session!.token = "isolated-credential-two";
  expect(editorKey(render())).not.toBe(original);
  workspace.session!.token = ""; workspace.session!.expiresAt = "2026-10-02T12:00:00Z";
  const firstCookie = editorKey(render());
  workspace.session!.expiresAt = "2026-10-02T14:00:00Z";
  const nextCookie = editorKey(render());
  expect(nextCookie).not.toBe(firstCookie);
  workspace.session!.principal.permissions = ["case:read"];
  expect(editorKey(render())).not.toBe(nextCookie);
  workspace.session = null;
  expect(editorKey(render())).toBeNull();
});

it("retained scenario selection is session keyed and foreign tenant never mounts its reader", () => {
  location.search = {tenant: "tenant-test", case_id: "case-test", revision: 2, work_sha256: "a".repeat(64), evidence_id: "scenario-test", evidence_sha256: "b".repeat(64)};
  const initial = editorKey(ScenariosScreen()); expect(initial).not.toBeNull();
  workspace.session!.token = "rotated-session";
  expect(editorKey(ScenariosScreen())).not.toBe(initial);
  location.search.tenant = "other-tenant";
  const child = (ScenariosScreen().props.children as ReactElement[]).at(-1)!;
  expect(child.type).toBe("p"); expect(child.props.role).toBe("alert");
});
