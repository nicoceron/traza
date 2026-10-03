// Stable workspace-bound finding addresses (S09). The session must match the URL
// workspace before any read; malformed identifiers never reach a private loader.
const identifier = /^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/;
export const findingRoutePath = "/w/$workspaceId/findings/$caseId" as const;
export type FindingSearch = { revision?: number; check?: string };

export function validFindingAddress(workspaceId: string, caseId: string) {
  return identifier.test(workspaceId) && identifier.test(caseId);
}
export function findingSearch(search: Record<string, unknown>): FindingSearch {
  const revision = typeof search.revision === "number" ? search.revision : typeof search.revision === "string" && /^[1-9]\d{0,8}$/.test(search.revision) ? Number(search.revision) : null;
  return {
    ...(revision !== null && Number.isSafeInteger(revision) && revision >= 1 ? { revision } : {}),
    ...(typeof search.check === "string" && identifier.test(search.check) ? { check: search.check } : {}),
  };
}
