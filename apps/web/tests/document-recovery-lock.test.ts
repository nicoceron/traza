import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { DocumentsTab, OwnershipTab, RequestsTab } from "../src/components/CaseDocumentsWorkspace";
import { initialContent, type Work } from "../src/workflows";

afterEach(() => vi.unstubAllGlobals());
it.each([DocumentsTab, RequestsTab, OwnershipTab])("keeps document recovery disabled while the parent has unsaved edits (%s)", Component => {
  const marker = { key: crypto.randomUUID(), digest: "a".repeat(64), action: "extraction.correct:extraction-test" };
  vi.stubGlobal("sessionStorage", { getItem: () => JSON.stringify(marker) });
  const work = { case_id: "case-test", tenant_id: "tenant-test", kind: "shortlist", title: "Synthetic case", content: initialContent("actor-test"), evidence: [] } as unknown as Work;
  const render = (disabled: boolean) => renderToStaticMarkup(createElement(Component, { work, tenant: "tenant-test", principal: "actor-test", token: "isolated-test-token", permissions: [], disabled, onCaseChanged: async () => {} }));
  expect(render(true)).toMatch(/<button[^>]*disabled=""[^>]*>Reconciliar operación<\/button>/);
  expect(render(false)).toMatch(/<button(?:(?!disabled)[^>])*>Reconciliar operación<\/button>/);
});
