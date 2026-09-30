import { redirect } from "@tanstack/react-router";

// Stable case deep links. The legacy `/cases?case=` bookmark redirects to the
// exact case path; unknown or malformed identifiers stay in the library.
export const caseIdPattern = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/;
export const draftIdPattern = /^draft-[a-f0-9]{40}$/;
export type CasesSearch = { case?: string; login?: "failed" };

export function casesSearch(search: Record<string, unknown>): CasesSearch {
  return {
    ...(typeof search.case === "string" && caseIdPattern.test(search.case) ? { case: search.case } : {}),
    ...(search.login === "failed" ? { login: "failed" as const } : {}),
  };
}
// TanStack passes unknown raw search keys through to beforeLoad, so re-validate here.
export function legacyCaseRedirect({ search }: { search: Record<string, unknown> }) {
  const caseId = casesSearch(search).case;
  if (caseId) throw redirect({ to: "/cases/$caseId", params: { caseId }, replace: true });
}
export function validCaseId(value: string) { return caseIdPattern.test(value) ? value : null; }
