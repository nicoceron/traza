// Session-key boundaries are rendered from the actual route/workspace components.
import { beforeEach, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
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
beforeEach(() => { workspace.session = { token: "isolated-credential-one", principal: { tenant_id: "tenant-test", principal_id: "actor-test", permissions: ["case:read", "case:write"] } }; });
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
