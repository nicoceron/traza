/** Closed lifecycle artifact-removal routes; no arbitrary report object paths. */
export function reportRetentionRoute(path: string): { write: boolean; query: string[] } | null {
  if (/^\/v1\/lifecycle\/cases\/[\w.:-]+\/reports$/.test(path)) return { write: false, query: ["after", "limit"] };
  if (/^\/v1\/lifecycle\/reports\/[\w.:-]+\/retention-plan$/.test(path)) return { write: false, query: [] };
  if (/^\/v1\/lifecycle\/reports\/[\w.:-]+\/retire$/.test(path)) return { write: true, query: [] };
  if (/^\/v1\/lifecycle\/report-operations\/[a-f0-9-]{36}$/.test(path)) return { write: false, query: ["request_sha256"] };
  if (/^\/v1\/lifecycle\/report-removals\/[a-f0-9]{64}$/.test(path)) return { write: false, query: [] };
  if (/^\/v1\/lifecycle\/report-removals\/[a-f0-9]{64}\/resume$/.test(path)) return { write: true, query: [] };
  return null;
}
