import { z } from "zod";
import { privateCaseRequest } from "./private-cases";
import { publicJsonRead } from "./public-json";

// Mirrors cpdi_contracts.workspace; unknown fields or a changed group order fail closed.
const code = z.string().regex(/^[A-Z][A-Z0-9_]{1,80}$/);
const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const status = z.enum(["ok", "unavailable", "not_authorized", "not_configured", "query_too_short"]);
const groupShape = <K extends string, T extends z.ZodType>(kind: K, item: T) => ({ kind: z.literal(kind), status, limit: z.number().int().min(1).max(5), truncated: z.boolean(), safe_code: code.nullable(), items: z.array(item).max(5) });
function honest(value: { status: string; limit: number; truncated: boolean; safe_code: string | null; items: unknown[] }, context: z.RefinementCtx) {
  // An unavailable group never carries hidden items or pretends to be an empty match.
  if (value.items.length > value.limit || (value.status === "ok") === (value.safe_code !== null) || (value.status !== "ok" && (value.items.length || value.truncated))) context.addIssue({ code: "custom", message: "SEARCH_GROUP_STATE_INVALID" });
}
export const companyHitSchema = z.strictObject({ candidate_id: z.string().regex(/^company-candidate-[a-f0-9]{64}$/), name: z.string().min(1).max(500), identifier_masked: z.string().regex(/^\*{6}\d{3}$/), source_ids: z.array(z.string().min(1)).min(1).max(10), match_method: z.enum(["exact_nit", "exact_name", "token_prefix", "typo_suggestion"]), identity_status: z.literal("source_observation_not_canonical") });
export const territoryHitSchema = z.strictObject({ geography_id: z.string().min(1).max(256), scheme: z.literal("DIVIPOLA"), level: z.enum(["department", "municipality"]), code: z.string().regex(/^\d{2}(?:\d{3})?$/), name: z.string().min(1).max(300), parent_geography_id: z.string().max(256).nullable(), geography_version_id: z.string().min(1) });
export const questionRoutes = ["/customers", "/suppliers", "/screening", "/markets", "/scenarios", "/investigations"] as const;
export const questionHitSchema = z.strictObject({ capability_id: z.string().regex(/^[a-z][a-z0-9_.-]{2,80}$/), title: z.string().min(1).max(300), answers: z.string().max(500), limitation: z.string().max(500), route: z.enum(questionRoutes), kind: z.enum(["workflow", "reviewed_recipe", "scenario_template"]) });
const caseKind = z.enum(["opportunity", "shortlist", "relationship", "market", "case"]);
export const caseHitSchema = z.strictObject({ case_id: id, title: z.string().min(1).max(300), kind: caseKind, status: z.string().max(80), revision: z.number().int().positive().nullable(), owner: id.nullable(), updated_at: z.string().datetime({ offset: true }) });
export const sourceHitSchema = z.strictObject({ asset_id: z.string().min(1).max(256), title: z.string().min(1).max(500), resource_kind: z.string().max(120), source_system_id: z.string().max(160), publisher_name: z.string().max(500).nullable(), status: z.string().max(80), access_class: z.string().max(80) });
const groups = {
  companies: z.strictObject({ ...groupShape("companies", companyHitSchema), partial: z.boolean() }).superRefine(honest),
  territories: z.strictObject(groupShape("territories", territoryHitSchema)).superRefine(honest),
  questions: z.strictObject(groupShape("questions", questionHitSchema)).superRefine(honest),
  cases: z.strictObject(groupShape("cases", caseHitSchema)).superRefine(honest),
  sources: z.strictObject(groupShape("sources", sourceHitSchema)).superRefine(honest),
};
export const workspaceSearchSchema = z.strictObject({ schema_version: z.literal("workspace-search/1"), query: z.string().min(2).max(120), scope: z.enum(["public", "private"]), groups: z.array(z.discriminatedUnion("kind", [groups.companies, groups.territories, groups.questions, groups.cases, groups.sources])), deadline_ms: z.number().int().positive() });
export type WorkspaceSearch = z.infer<typeof workspaceSearchSchema>;
export type SearchGroup = WorkspaceSearch["groups"][number];
export type CompanyHit = z.infer<typeof companyHitSchema>;
export type TerritoryHit = z.infer<typeof territoryHitSchema>;
export type QuestionHit = z.infer<typeof questionHitSchema>;
export type CaseHit = z.infer<typeof caseHitSchema>;
export type SourceHit = z.infer<typeof sourceHitSchema>;
export const groupOrder = { public: ["companies", "territories", "questions", "sources"], private: ["companies", "territories", "questions", "cases", "sources"] } as const;
export const groupLabels: Record<SearchGroup["kind"], string> = { companies: "Empresas · observaciones de directorio", territories: "Territorios · DIVIPOLA", questions: "Preguntas y flujos soportados", cases: "Casos de tu organización", sources: "Fuentes y metadatos" };
export const statusLabels: Record<SearchGroup["status"], string> = { ok: "", unavailable: "No disponible en este momento; no significa que no existan resultados.", not_authorized: "Tu acceso no incluye este grupo.", not_configured: "Esta fuente no está configurada en este entorno.", query_too_short: "Escribe al menos tres caracteres para buscar empresas." };

/** One bounded request per settled query; the caller discards results for an edited query. */
export async function searchWorkspace(query: string, session: { token: string } | null, signal?: AbortSignal): Promise<WorkspaceSearch> {
  const text = query.trim();
  if (text.length < 2 || text.length > 120) throw new Error("SEARCH_QUERY_INVALID");
  const raw = session ? await privateCaseRequest(session.token, `/v1/search?${new URLSearchParams({ query: text })}`, undefined, undefined, signal) : await publicJsonRead("/v1/search/public", { query: text }, signal);
  const result = workspaceSearchSchema.parse(raw);
  const scope = session ? "private" : "public";
  if (result.query !== text || result.scope !== scope || result.groups.map(item => item.kind).join() !== groupOrder[scope].join()) throw new Error("SEARCH_SCOPE_MISMATCH");
  return result;
}

export type SearchLink =
  | { to: "/screening"; search: { q: string; candidate?: string; entity: undefined; tab: "overview" } }
  | { to: "/markets"; search: { department: string; municipality: string | undefined } }
  | { to: "/cases/$caseId" | "/cases/$caseId/opportunity" | "/cases/$caseId/shortlist"; params: { caseId: string } }
  | { to: "/sources"; search: { q: string; asset: string } }
  | { to: "/investigations"; search: { q: string } }
  | { to: "/customers" | "/suppliers" | "/scenarios" }
  | { to: "/markets"; search: { department: undefined; municipality: undefined } };

/** Deep links carry public identifiers or the tenant's own case path, never private text. */
export function searchLink(hit: { kind: "companies"; item: CompanyHit } | { kind: "territories"; item: TerritoryHit } | { kind: "questions"; item: QuestionHit } | { kind: "cases"; item: CaseHit } | { kind: "sources"; item: SourceHit }, _query: string): SearchLink {
  switch (hit.kind) {
    case "companies": return { to: "/screening", search: { q: hit.item.name.slice(0, 160), candidate: hit.item.candidate_id, entity: undefined, tab: "overview" } };
    case "territories": return hit.item.level === "department" ? { to: "/markets", search: { department: hit.item.geography_id, municipality: undefined } } : { to: "/markets", search: { department: hit.item.parent_geography_id ?? "", municipality: hit.item.geography_id } };
    case "cases": return { to: hit.item.kind === "opportunity" ? "/cases/$caseId/opportunity" : hit.item.kind === "shortlist" ? "/cases/$caseId/shortlist" : "/cases/$caseId", params: { caseId: hit.item.case_id } };
    case "sources": return { to: "/sources", search: { q: hit.item.title.slice(0, 160), asset: hit.item.asset_id } };
    case "questions": {
      const route = hit.item.route;
      if (route === "/screening") return { to: "/screening", search: { q: "", entity: undefined, tab: "overview" } };
      if (route === "/markets") return { to: "/markets", search: { department: undefined, municipality: undefined } };
      if (route === "/investigations") return { to: "/investigations", search: { q: "" } };
      return { to: route };
    }
  }
}
