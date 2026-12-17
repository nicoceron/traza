import { z } from "zod";
import { buyerCommercialContextSchema, requirePublicBuyerChannel, type BuyerChannel } from "./buyer-intent";
import { publicJsonRead } from "./public-json";
import { privateCaseRequest } from "./private-cases";

const digest = z.string().regex(/^[a-f0-9]{64}$/);
const snapshotId = z.string().regex(/^bd-[a-f0-9]{64}$/);
const observationId = z.string().regex(/^bo-[a-f0-9]{64}$/);
export const stageSchema = z.enum(["plans", "processes", "contracts"]);
export const stageLabels = { plans: "Planes publicados", processes: "Procesos publicados", contracts: "Contratos registrados" } as const;
const sources = { plans: "9sue-ezhx", processes: "p6dx-8zbt", contracts: "jbjy-vk9h" } as const;
const dates = { plans: "plan_year", processes: "first_publication", contracts: "signature" } as const;
export const dateLabels = { plan_year: "Año del plan", first_publication: "Primera publicación", signature: "Firma del contrato" } as const;
export const referenceDateLabels = { plans: "Inicio esperado · texto fuente", processes: "Primera publicación", contracts: "Firma del contrato" } as const;
export const endDateLabels = { plans: "Recepción esperada · texto fuente", processes: "Recepción de respuestas · no acredita cierre vigente", contracts: "Fin contractual publicado" } as const;
const publicTerm = z.string().min(3).max(80).refine(value => value === value.split(/\s+/u).filter(Boolean).join(" ") && !/[\x00-\x1f%_\\;<>=?&]/u.test(value) && !value.includes("://"), "Usa una frase literal de 3–80 caracteres, sin URL, comodines ni operadores.");
export function colombianToday() {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "America/Bogota", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}
export const buyerScopeSchema = z.strictObject({
  stage: stageSchema, term: publicTerm, year: z.number().int().min(2022).max(9998),
  order: z.enum(["recent", "upcoming"]).optional(), window_start: z.iso.date().optional(),
  page: z.number().int().min(2).max(10).optional(), revision: z.string().regex(/^[0-9]{1,20}$/).optional(),
  department: z.string().regex(/^\d{2}$/).nullable().default(null), limit: z.number().int().min(1).max(50).default(20),
}).refine(scope => Boolean(scope.page) === Boolean(scope.revision), "Reinicia la búsqueda para consultar otra página.")
  .refine(scope => (scope.order === "upcoming") === Boolean(scope.window_start) && (!scope.window_start || Number(scope.window_start.slice(0, 4)) >= scope.year), "El inicio debe ser del año elegido o posterior.")
  .refine(scope => scope.stage !== "plans" || (!scope.order && scope.department === null), "Los planes solo admiten alcance nacional; no se aplica filtro departamental.");
export type BuyerScope = z.infer<typeof buyerScopeSchema>;
export function officialBuyerUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password && (!url.port || url.port === "443") && ["community.secop.gov.co", "www.colombiacompra.gov.co", "www.datos.gov.co"].includes(url.hostname);
  } catch { return false; }
}
const text = z.string().max(500).nullable();
export const buyerObservationSchema = z.strictObject({
  observation_id: observationId, source_row_id: z.string().min(1).max(150), record_id: z.string().min(1).max(300),
  buyer_name: z.string().min(1).max(500), buyer_identifier: text, buyer_department: text, buyer_city: text,
  description: z.string().min(1).max(12000), classification: z.string().max(4000).nullable(), source_status: text,
  reference_date: text, end_date: text, source_url: z.string().max(2000).refine(officialBuyerUrl).nullable(),
});
export const buyerSnapshotSchema = z.strictObject({
  schema_version: z.literal("buyer-discovery/1"), snapshot_id: snapshotId, scope: buyerScopeSchema,
  dataset_id: z.string().regex(/^[a-z0-9]{4}-[a-z0-9]{4}$/), source_url: z.string(), source_revision: z.string().min(1).max(100),
  date_basis: z.enum(["plan_year", "first_publication", "signature"]), geography_basis: z.enum(["buyer_registration", "national_only"]),
  observed_at: z.string().datetime({ offset: true }), query_sha256: digest, schema_sha256: digest, projection_sha256: digest,
  rows: z.array(buyerObservationSchema).max(50), returned_count: z.number().int().min(0).max(50), truncated: z.boolean(),
  limitations: z.array(z.string().max(500)).min(1).max(20),
}).superRefine((snapshot, context) => {
  const problem = (message: string) => context.addIssue({ code: "custom", message });
  if (snapshot.dataset_id !== sources[snapshot.scope.stage] || snapshot.source_url !== `https://www.datos.gov.co/d/${snapshot.dataset_id}`) problem("BUYER_SOURCE_MISMATCH");
  if (snapshot.scope.revision && snapshot.scope.revision !== snapshot.source_revision) problem("BUYER_SOURCE_CHANGED");
  if (snapshot.date_basis !== dates[snapshot.scope.stage] || snapshot.geography_basis !== (snapshot.scope.stage === "plans" ? "national_only" : "buyer_registration")) problem("BUYER_SCOPE_MISMATCH");
  if (snapshot.returned_count !== snapshot.rows.length || snapshot.rows.length > snapshot.scope.limit || (snapshot.truncated && snapshot.rows.length !== snapshot.scope.limit)) problem("BUYER_COUNT_MISMATCH");
  if (new Set(snapshot.rows.map(row => row.source_row_id)).size !== snapshot.rows.length || new Set(snapshot.rows.map(row => row.observation_id)).size !== snapshot.rows.length) problem("BUYER_DUPLICATE_ROWS");
});
export const buyerResultSchema = z.strictObject({ snapshot: buyerSnapshotSchema, cache_state: z.enum(["fetched", "reused"]) });
export type BuyerSnapshot = z.infer<typeof buyerSnapshotSchema>;
export type BuyerObservation = z.infer<typeof buyerObservationSchema>;
export type BuyerResult = z.infer<typeof buyerResultSchema>;
export const saveOpportunitySchema = z.strictObject({
  snapshot_id: snapshotId, observation_ids: z.array(observationId).min(1).max(10), title: z.string().min(3).max(300).refine(value => Boolean(value.trim())),
  offering_kind: z.enum(["goods", "service", "mixed"]), commercial_context: buyerCommercialContextSchema.optional(), specification: z.string().max(5000).default(""), note: z.string().max(5000).default(""),
}).refine(value => !value.commercial_context || value.commercial_context.buyer_channel === "public_institutions", "BUYER_CHANNEL_UNSUPPORTED").refine(value => new Set(value.observation_ids).size === value.observation_ids.length, "Selecciona observaciones distintas.");
export type SaveOpportunity = z.infer<typeof saveOpportunitySchema>;
export const opportunityEvidenceSchema = z.strictObject({
  case_id: z.string().min(1), tenant_id: z.string().min(1), case_version: z.number().int().min(1), snapshot: buyerSnapshotSchema,
  intent: saveOpportunitySchema, saved_at: z.string(), evidence_sha256: digest,
}).refine(value => value.intent.snapshot_id === value.snapshot.snapshot_id && value.intent.observation_ids.every(id => value.snapshot.rows.some(row => row.observation_id === id)), "BUYER_CASE_SELECTION_MISMATCH");
export type OpportunityEvidence = z.infer<typeof opportunityEvidenceSchema>;

/** P01 canonical JSON for these DTOs: ASCII field keys, integral numbers, UTF-8 strings. */
export function canonicalJson(value: unknown): string {
  if (value === null || typeof value === "string" || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number" && Number.isSafeInteger(value)) return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (typeof value === "object" && value) return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${canonicalJson((value as Record<string, unknown>)[key])}`).join(",")}}`;
  throw new Error("BUYER_CANONICAL_VALUE_INVALID");
}
export async function canonicalHash(value: unknown): Promise<string> {
  if (!globalThis.crypto?.subtle) throw new Error("BUYER_HASH_REQUIRES_SECURE_CONTEXT");
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonicalJson(value)));
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, "0")).join("");
}
export async function verifySnapshotHashes(snapshot: BuyerSnapshot) {
  const { snapshot_id, ...payload } = snapshot;
  if (snapshot.projection_sha256 !== await canonicalHash(snapshot.rows) || snapshot_id !== `bd-${await canonicalHash(payload)}`) throw new Error("BUYER_SNAPSHOT_HASH_MISMATCH");
  await Promise.all(snapshot.rows.map(async row => {
    if (row.observation_id !== `bo-${await canonicalHash({ dataset_id: snapshot.dataset_id, source_row_id: row.source_row_id })}`) throw new Error("BUYER_OBSERVATION_ID_MISMATCH");
  }));
}
export async function readBuyers(scope: BuyerScope, signal: AbortSignal, channel: BuyerChannel = "public_institutions", progress?: (message: string) => void): Promise<BuyerResult> {
  requirePublicBuyerChannel(channel);
  const checked = buyerScopeSchema.parse(scope);
  return validateBuyerResult(await publicJsonRead("/v1/buyer-discovery", {
    ...(checked.order ? {order: checked.order} : {}),
    ...(checked.window_start ? {window_start: checked.window_start} : {}),
    ...(checked.page && checked.revision ? {page: String(checked.page), revision: checked.revision} : {}),
    buyer_channel: channel, stage: checked.stage, term: checked.term, year: String(checked.year), limit: String(checked.limit), ...(checked.department ? { department: checked.department } : {}),
  }, signal, progress), checked);
}
export async function validateBuyerResult(data: unknown, checked: BuyerScope): Promise<BuyerResult> {
  const result = buyerResultSchema.safeParse(data);
  if (!result.success) throw new Error("BUYER_RESPONSE_INVALID");
  if (canonicalJson(result.data.snapshot.scope) !== canonicalJson(checked)) throw new Error("BUYER_RESPONSE_SCOPE_MISMATCH");
  // Public LAN reads remain available. Private save/readback always requires WebCrypto.
  if (globalThis.crypto?.subtle) await verifySnapshotHashes(result.data.snapshot);
  return result.data;
}
export async function validateOpportunityEvidence(payload: unknown, tenant: string, requestDigest?: string): Promise<OpportunityEvidence> {
  const checked = opportunityEvidenceSchema.safeParse(payload);
  if (!checked.success) throw new Error("BUYER_CASE_RESPONSE_INVALID");
  const evidence = checked.data;
  if (evidence.tenant_id !== tenant) throw new Error("TENANT_SCOPE_MISMATCH");
  await verifySnapshotHashes(evidence.snapshot);
  if (requestDigest && await canonicalHash(evidence.intent) !== requestDigest) throw new Error("BUYER_CASE_REQUEST_MISMATCH");
  if (evidence.evidence_sha256 !== await canonicalHash({ snapshot: evidence.snapshot, intent: evidence.intent })) throw new Error("BUYER_CASE_EVIDENCE_HASH_MISMATCH");
  return evidence;
}
export async function readOpportunity(token: string, tenant: string, caseId: string, requestDigest?: string) {
  const evidence = await validateOpportunityEvidence(await privateCaseRequest(token, `/v1/cases/${encodeURIComponent(caseId)}/opportunity`), tenant, requestDigest);
  if (evidence.case_id !== caseId) throw new Error("BUYER_CASE_ID_MISMATCH");
  return evidence;
}

/** Local private evidence packet, not an issued report. No transport or credential fields. */
export async function opportunityEvidencePacket(evidence: OpportunityEvidence) {
  const validated = await validateOpportunityEvidence(evidence, evidence.tenant_id);
  const id = validated.case_id.replace(/[^A-Za-z0-9._-]/g, "_").slice(0, 128);
  return {
    filename: `cpdi-opportunity-evidence-${id}-v${validated.case_version}.json`,
    contentType: "application/json;charset=utf-8",
    text: JSON.stringify(validated, null, 2) + "\n",
  };
}

/** Editing invalidates in-flight public results, including transports that ignore abort. */
export class ScopeEpoch {
  private epoch = 0;
  invalidate() { return ++this.epoch; }
  current(value: number) { return value === this.epoch; }
}
