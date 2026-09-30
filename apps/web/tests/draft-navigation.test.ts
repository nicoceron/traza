// Component wiring only; browser history and focus were checked in the local run.
import { createElement, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import { UnsavedChangesGuard, type ServerDraft } from "../src/components/DraftRecovery";

const harness = vi.hoisted(() => ({ options: null as null | { shouldBlockFn: () => boolean; enableBeforeUnload: () => boolean; withResolver: boolean }, footer: null as ReactNode, reset: vi.fn(), proceed: vi.fn(), description: null as ReactNode }));
vi.mock("@tanstack/react-router", () => ({ useBlocker: (options: NonNullable<typeof harness.options>) => { harness.options = options; return { status: "blocked", reset: harness.reset, proceed: harness.proceed }; } }));
vi.mock("../src/components/ui/dialog", () => ({
  Dialog: ({ children }: { children: ReactNode }) => children,
  DialogContent: ({ children }: { children: ReactNode }) => children,
  DialogTitle: ({ children }: { children: ReactNode }) => children,
  DialogDescription: ({ children }: { children: ReactNode }) => { harness.description = children; return children; },
  DialogFooter: ({ children }: { children: ReactNode }) => { harness.footer = children; return children; },
}));
const sync = (changes: Partial<ServerDraft> = {}): ServerDraft => ({ status: "saved", existing: null, savedAt: "2026-09-30T10:00:00Z", synced: true, busy: false, adopt: () => null, discard: vi.fn(async () => true), retry: () => {}, ...changes });
function render(dirty: boolean, value: ServerDraft) { return renderToStaticMarkup(createElement(UnsavedChangesGuard, { dirty, sync: value })); }
function button(label: string) { const found = (harness.footer as ReactElement<{ children: ReactNode; onClick: () => void }>[]).find(item => isValidElement(item) && item.props.children === label); if (!found) throw new Error(`Missing ${label}`); return found.props; }
beforeEach(() => { harness.reset.mockClear(); harness.proceed.mockClear(); harness.options = null; });

it("blocks in-app navigation for unsaved edits but warns on unload only before the server draft holds them", () => {
  render(false, sync());
  expect(harness.options?.withResolver).toBe(true);
  expect(harness.options?.shouldBlockFn()).toBe(false);
  render(true, sync());
  expect(harness.options?.shouldBlockFn()).toBe(true);
  expect(harness.options?.enableBeforeUnload()).toBe(false);
  expect(String(harness.description)).toContain("borrador privado en el servidor");
  const html = render(true, sync({ synced: false, status: "saving" }));
  expect(harness.options?.enableBeforeUnload()).toBe(true);
  expect(html).toContain("Salir sin guardar");
});

it("keeps the draft when leaving, discards it only on the explicit action and can stay", async () => {
  const value = sync();
  render(true, value);
  button("Permanecer").onClick();
  expect(harness.reset).toHaveBeenCalledOnce();
  button("Salir y conservar el borrador").onClick();
  expect(harness.proceed).toHaveBeenCalledOnce();
  expect(value.discard).not.toHaveBeenCalled();
  button("Descartar borrador y salir").onClick();
  await vi.waitFor(() => expect(harness.proceed).toHaveBeenCalledTimes(2));
  expect(value.discard).toHaveBeenCalledOnce();
  const failing = sync({ discard: vi.fn(async () => false) });
  render(true, failing);
  button("Descartar borrador y salir").onClick();
  await vi.waitFor(() => expect(failing.discard).toHaveBeenCalledOnce());
  expect(harness.proceed).toHaveBeenCalledTimes(2);
});
