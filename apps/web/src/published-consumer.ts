import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { surveyIndicatorSchema } from "./survey";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

export const publishedLimitations = [
  "Cada celda conserva su pregunta, población, dominio, periodo y denominador publicados. La selección no establece comparabilidad, diferencias significativas ni un total combinado.",
  "No se infiere demanda, clientes, disposición a pagar ni valores para otras geografías. No se enlazan personas, hogares ni empresas.",
  "La cobertura se limita a las tablas materializadas y verificadas. Una búsqueda de metadatos o un resultado vacío no produce una estimación.",
  "Los intervalos, márgenes y niveles no publicados o no verificados permanecen desconocidos. Se conservan las limitaciones de cada fuente y los valores originales."
];

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const text = z.string().min(1);
export const publishedFamilies = ["ECC", "ENUT", "ENLEC", "ENPH", "ENTIC Hogares", "ECV", "EGIT", "EMICRON", "Multipurpose"] as const;
const family = z.enum(publishedFamilies);
export const selectionSchema = z.strictObject({
  indicator_id: text.max(200), row_sha256: digest, question_id: digest,
  period: text.max(100), domain_id: digest, cohort_id: digest,
});
export const publishedCellSchema = z.strictObject({ row_json: text.max(32768), selection: selectionSchema });
export type PublishedCell = z.infer<typeof publishedCellSchema>;
export const catalogQuerySchema = z.strictObject({
  family, query: z.string().max(120).default(""), question_id: digest.nullable().default(null),
  period: text.max(100).nullable().default(null), domain_id: digest.nullable().default(null),
  cohort_id: digest.nullable().default(null), offset: z.number().int().min(0).max(100000).default(0),
  limit: z.number().int().min(1).max(25).default(25),
});
export type CatalogQuery = z.infer<typeof catalogQuerySchema>;
const facet = z.strictObject({ id: text.max(4000), label: text.max(4000), count: z.number().int().positive() });
const catalogSchema = z.strictObject({
  schema_version: z.literal("published-consumer-catalog/1"), request: catalogQuerySchema,
  registry_revision: digest, source_revisions: z.record(z.string(), digest),
  families: z.array(z.strictObject({ family, count: z.number().int().nonnegative() })).length(9),
  questions: z.array(facet).max(1000), periods: z.array(facet).max(100),
  domains: z.array(facet).max(1000), cohorts: z.array(facet).max(2000),
  items: z.array(publishedCellSchema).max(25), total: z.number().int().nonnegative(),
  status: z.enum(["published_estimates", "no_matching_estimates", "not_materialized"]),
  limitations: z.array(text), sha256: digest,
});
export type PublishedCatalog = z.infer<typeof catalogSchema>;
export const publishedRequestSchema = z.strictObject({
  title: text.max(200), question: text.max(1000), registry_revision: digest,
  cells: z.array(selectionSchema).min(1).max(20),
}).refine(value => value.title.trim() && value.question.trim()
  && new Set(value.cells.map(cell => cell.indicator_id)).size === value.cells.length);
export type PublishedRequest = z.infer<typeof publishedRequestSchema>;
const briefSchema = z.strictObject({
  schema_version: z.literal("published-consumer-brief/1"), tenant_id: text, principal_id: text,
  request: publishedRequestSchema,
  snapshot: z.strictObject({ registry_revision: digest, source_revisions: z.record(z.string(), digest), cells: z.array(publishedCellSchema).min(1).max(20) }),
  limitations: z.array(text).length(4), sha256: digest,
});
export type PublishedBrief = z.infer<typeof briefSchema>;

function active(current: () => boolean) {
  if (!current()) throw new Error("PUBLISHED_REQUEST_SUPERSEDED");
}

async function textHash(value: string) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))))
    .map(byte => byte.toString(16).padStart(2, "0")).join("");
}

export function publishedRecord(cell: PublishedCell) {
  return surveyIndicatorSchema.parse(JSON.parse(cell.row_json));
}

export async function validatePublishedCell(value: unknown): Promise<PublishedCell> {
  const cell = publishedCellSchema.parse(value);
  if (new TextEncoder().encode(cell.row_json).length > 32768
    || await textHash(cell.row_json) !== cell.selection.row_sha256) throw new Error("PUBLISHED_CELL_HASH_INVALID");
  const raw = JSON.parse(cell.row_json);
  const row = publishedRecord(cell);
  const cultural = ["ECC", "ENUT", "ENLEC"].includes(row.family);
  const question = cultural ? raw.question : raw.label;
  const locator = row.source_locator;
  const sheet = "sheet" in locator ? locator.sheet : locator.worksheet;
  if (!publishedFamilies.includes(row.family as typeof publishedFamilies[number]) || !question
    || cell.selection.indicator_id !== row.indicator_id || cell.selection.period !== row.period
    || cell.selection.question_id !== await canonicalHash([row.family, row.source_url, row.source_sha256, sheet, question])
    || cell.selection.domain_id !== await canonicalHash({ geography: raw.geography, geographic_scope: raw.geographic_scope ?? null })
    || cell.selection.cohort_id !== await canonicalHash({ cohort: raw.cohort, population: raw.population, denominator: raw.denominator ? { kind: raw.denominator.kind, label: raw.denominator.label, unit: raw.denominator.unit } : null, unit: raw.unit })) {
    throw new Error("PUBLISHED_CELL_BINDING_INVALID");
  }
  return cell;
}

export async function readPublishedCatalog(token: string, requested: CatalogQuery, current: () => boolean) {
  active(current);
  const body = catalogQuerySchema.parse(requested);
  const response = await privateCaseRequest(token, "/v1/published-consumer-briefs/catalog", body, crypto.randomUUID());
  active(current);
  const catalog = catalogSchema.parse(response);
  const { sha256, ...rest } = catalog;
  if (sha256 !== await canonicalHash(rest) || await canonicalHash(catalog.request) !== await canonicalHash(body)
    || catalog.items.length > Math.min(body.limit, Math.max(0, catalog.total - body.offset))
    || (catalog.status === "published_estimates") !== (catalog.total > 0)
    || catalog.families.map(item => item.family).join() !== publishedFamilies.join()) throw new Error("PUBLISHED_CATALOG_BINDING_INVALID");
  for (const cell of catalog.items) {
    await validatePublishedCell(cell);
    if (publishedRecord(cell).family !== body.family
      || ["question_id", "period", "domain_id", "cohort_id"].some(key => body[key as keyof CatalogQuery] !== null
        && body[key as keyof CatalogQuery] !== cell.selection[key as keyof typeof cell.selection])) throw new Error("PUBLISHED_CATALOG_SCOPE_INVALID");
  }
  active(current);
  return catalog;
}

export async function validatePublishedBrief(value: unknown, scope: WorkActor, expected?: PublishedRequest) {
  const brief = briefSchema.parse(value);
  const { sha256, ...rest } = brief;
  if (brief.tenant_id !== scope.tenant || brief.principal_id !== scope.actor
    || sha256 !== await canonicalHash(rest)
    || JSON.stringify(brief.limitations) !== JSON.stringify(publishedLimitations)
    || brief.request.registry_revision !== brief.snapshot.registry_revision
    || await canonicalHash(brief.request.cells) !== await canonicalHash(brief.snapshot.cells.map(cell => cell.selection))
    || expected && await canonicalHash(brief.request) !== await canonicalHash(expected)) throw new Error("PUBLISHED_BRIEF_BINDING_INVALID");
  for (const cell of brief.snapshot.cells) await validatePublishedCell(cell);
  return brief;
}

export async function previewPublishedBrief(token: string, scope: WorkActor, request: PublishedRequest, current: () => boolean) {
  active(current);
  const body = publishedRequestSchema.parse(request);
  const response = await privateCaseRequest(token, "/v1/published-consumer-briefs/preview", body, crypto.randomUUID());
  active(current);
  const brief = await validatePublishedBrief(response, scope, body);
  active(current);
  return brief;
}

export async function savePublishedBrief(token: string, scope: WorkActor, value: PublishedBrief, current: () => boolean) {
  active(current);
  const brief = await validatePublishedBrief(value, scope);
  active(current);
  const content = initialContent(scope.actor);
  content.scope.question = brief.request.question;
  content.scope.geography = "Dominios publicados de cada celda; no se combinan poblaciones";
  return mutateWork(token, scope, "create", "/v1/published-consumer-briefs", {
    kind: "market", title: brief.request.title, content, published_brief: brief.request,
    preview_sha256: brief.sha256, opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "",
  }, current);
}
