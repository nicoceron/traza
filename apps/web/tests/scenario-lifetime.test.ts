import { expect, it, vi } from "vitest";
import type { ReactElement } from "react";
const lifecycle = vi.hoisted(() => ({ setups: [] as (() => void | (() => void))[], reconcile: vi.fn(async () => ({})) }));
vi.mock("react", async importActual => ({
  ...await importActual<typeof import("react")>(),
  useRef: (current: unknown) => ({ current }),
  useState: (initial: unknown) => [typeof initial === "function" ? initial() : initial, () => {}],
  useLayoutEffect: (setup: () => void | (() => void)) => lifecycle.setups.push(setup),
  useEffect: () => {},
}));
vi.mock("../src/workflows", () => ({ workPending: () => ({ key: "retained-command" }), reconcileWork: lifecycle.reconcile }));
import { RetainedScenarioWorkspace } from "../src/components/RetainedScenarioWorkspace";
function findButton(value: unknown): ReactElement<{ onClick: () => void; children: unknown }> | null {
  if (!value || typeof value !== "object") return null;
  if (Array.isArray(value)) return value.map(findButton).find(Boolean) ?? null;
  const element = value as ReactElement<{ onClick: () => void; children: unknown }>;
  if (element.type === "button" && element.props.children === "Reconciliar guardado del escenario") return element;
  return findButton(element.props?.children);
}
it("StrictMode effect replay re-enables the mounted editor while real cleanup blocks old actions", async () => {
  const tree = RetainedScenarioWorkspace({ token: "isolated", tenant: "tenant-test", actor: "actor-test", canWrite: true, selection: { tenant: "tenant-test", case_id: "case-test", revision: 1, work_sha256: "a".repeat(64), evidence_id: "scenario-test", evidence_sha256: "b".repeat(64) } });
  const setup = lifecycle.setups[0]!, firstCleanup = setup();
  if (typeof firstCleanup === "function") firstCleanup();
  const mountedCleanup = setup();
  findButton(tree)!.props.onClick();
  await vi.waitFor(() => expect(lifecycle.reconcile).toHaveBeenCalledOnce());
  if (typeof mountedCleanup === "function") mountedCleanup();
  findButton(tree)!.props.onClick();
  expect(lifecycle.reconcile).toHaveBeenCalledOnce();
});
