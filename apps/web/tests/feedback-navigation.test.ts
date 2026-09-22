// Component wiring only; router/history and browser focus acceptance remain separate.
import { createElement, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FeedbackPanel } from "../src/components/FeedbackPanel";
import { initialContent, type Work } from "../src/workflows";
import { pendingFeedback } from "../src/feedback";
const harness = vi.hoisted(() => ({ options: null as null | { shouldBlockFn: () => boolean; enableBeforeUnload: () => boolean; withResolver: boolean }, footer: null as ReactNode, reset: vi.fn(), proceed: vi.fn(), dialog: null as null | { open: boolean; onOpenChange: (open: boolean) => void } }));
vi.mock("@tanstack/react-router", () => ({ useBlocker: (options: NonNullable<typeof harness.options>) => { harness.options = options; return { status: "blocked", reset: harness.reset, proceed: harness.proceed }; } }));
vi.mock("../src/components/ui", () => ({ Panel: ({ children }: { children: ReactNode }) => children, EmptyState: () => null, ErrorState: () => null }));
vi.mock("../src/components/ui/dialog", () => ({
  Dialog: (props: { children: ReactNode; open: boolean; onOpenChange: (open: boolean) => void }) => { harness.dialog = props; return props.children; },
  DialogContent: ({ children }: { children: ReactNode }) => children,
  DialogTitle: ({ children }: { children: ReactNode }) => children,
  DialogDescription: ({ children }: { children: ReactNode }) => children,
  DialogFooter: ({ children }: { children: ReactNode }) => { harness.footer = children; return children; },
}));
class Storage { values = new Map<string, string>(); getItem(key: string) { return this.values.get(key) ?? null; } setItem(key: string, value: string) { this.values.set(key, value); } removeItem(key: string) { this.values.delete(key); } }
const marker = { key: "11111111-1111-4111-8111-111111111111", digest: "a".repeat(64), action: "submit" };
const work: Work = { case_id: "test-case", tenant_id: "test-tenant", kind: "relationship", revision: 1, title: "Isolated", content: initialContent("test-actor"), evidence: [], updated_by: "test-actor", updated_at: "2026-09-22T00:00:00Z", decision_by: null, decision_at: null, previous_sha256: null, reopened_reason: null, sha256: "b".repeat(64) };
function render() { return renderToStaticMarkup(createElement(FeedbackPanel, { work, token: "", tenant: "test-tenant", actor: "test-actor", permissions: ["case:write"] })); }
function button(label: string) { const buttons = harness.footer as ReactElement<{ children: ReactNode; onClick: () => void; disabled?: boolean }>[]; const found = buttons.find(item => isValidElement(item) && item.props.children === label); if (!found) throw new Error("Missing dialog control"); return found.props; }
beforeEach(() => { vi.stubGlobal("sessionStorage", new Storage()); harness.reset.mockClear(); harness.proceed.mockClear(); harness.options = null; });
afterEach(() => { vi.unstubAllGlobals(); });
it("registers the documented router resolver and leaves clean feedback unblocked", () => {
  render();
  expect(harness.options?.withResolver).toBe(true);
  expect(harness.options?.shouldBlockFn()).toBe(false);
  expect(harness.options?.enableBeforeUnload()).toBe(false);
});
it("keeps an uncertain operation when remaining, closing the dialog, or explicitly leaving", () => {
  sessionStorage.setItem("cpdi-feedback-operation:test-tenant:test-actor", JSON.stringify(marker));
  const html = render();
  expect(harness.options?.shouldBlockFn()).toBe(true);
  expect(harness.options?.enableBeforeUnload()).toBe(true);
  expect(html).toContain("salir no cancela ni confirma el guardado");
  button("Permanecer en el caso").onClick();
  expect(harness.reset).toHaveBeenCalledOnce();
  expect(harness.proceed).not.toHaveBeenCalled();
  harness.dialog?.onOpenChange(false);
  expect(harness.reset).toHaveBeenCalledTimes(2);
  expect(button("Descartar texto y salir").disabled).toBe(false);
  button("Descartar texto y salir").onClick();
  expect(harness.proceed).toHaveBeenCalledOnce();
  expect(pendingFeedback("test-tenant", "test-actor")).toEqual(marker);
});
