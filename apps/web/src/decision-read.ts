export type DecisionRecipe = { recipe_id: string; title: string; source_url: string; dimensions: string[]; numbers: string[]; units: Record<string, string>; limitations: string[]; years: number[] };
export type DecisionCatalog = { recipes: DecisionRecipe[]; departments: { code: string; name: string }[] };
export type DecisionResult = { run_id: string; recipe: DecisionRecipe; department: { code: string; name: string }; year: number; rows: Record<string, unknown>[]; comparisons: Record<string, unknown>[]; evidence: { source_url: string; year: number; retrieved_at: string; body_sha256: string; size_bytes: number; query: string[][] }[]; empty_periods: number[]; cache_status: "fetched" | "reused" | "stale"; scratch_removed: boolean; upstream_error: string | null; territory_context?: { status: string; metrics?: { metric_version_id: string; rows: Record<string, unknown>[]; evidence: unknown[] }[] } };

export async function decisionRead<T>(path: string, parameters: Record<string, string> = {}, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams({ path, ...parameters });
  const response = await fetch(`/api/cpdi-public?${query}`, { ...(signal ? { signal } : {}), credentials: "omit", redirect: "error", headers: { Accept: "application/json" } });
  const value = await response.json();
  if (!response.ok) throw new Error(`${value?.error?.safe_message ?? "Análisis no disponible"} (${value?.error?.code ?? response.status})`);
  return value as T;
}

export function decisionRows(result: DecisionResult, period: number, term: string) {
  const normalized = term.toLocaleLowerCase("es-CO").trim();
  return result.rows.filter(row => row.year === period && (!normalized || result.recipe.dimensions.some(key => String(row[key] ?? "").toLocaleLowerCase("es-CO").includes(normalized))));
}
