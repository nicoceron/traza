import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { capabilityIds, capabilitySchema as capability } from "./source-capabilities";
export { capabilityIds } from "./source-capabilities";
import { OperationsRequestError, operationsRequest } from "./operations-client";
import { geoRefreshSchema, verifyGeoRefresh } from "./geo-refresh";

const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const hash = z.string().regex(/^[a-f0-9]{64}$/);
const code = z.string().regex(/^[A-Z][A-Z0-9_]{1,119}$/);
const datetime = z.string().datetime({ offset: true });
const mappingId = z.string().min(1).max(300).regex(/^[\x21-\x7e]+$/);
const serving = z.enum(["active", "quarantined", "withdrawn", "blocked_by_meaning_review"]);
const facet = z.enum(["unit", "grain", "universe", "crosswalk", "partition", "time_basis"]);
const gateSchema = z.strictObject({ gate: z.enum(["schema", "semantic", "freshness", "budget"]), state: z.enum(["passed", "attention", "failed", "not_evaluated"]), code, detail: z.string().min(1).max(300) });
const bindingSchema = z.strictObject({ capability_id: capability, label: z.string(), description: z.string(), operations: z.array(z.string().max(80)).max(12), evidence_kinds: z.array(z.enum(["procurement", "directory", "screening", "survey", "market"])).max(4), surfaces: z.array(z.string()).max(8), watches_depend: z.boolean() });
const servingSchema = z.strictObject({ capability_id: capability, state: serving, since: datetime.nullable(), customer_message: z.string().nullable(), decision_revision: z.number().int().positive().nullable(), blocking_contracts: z.array(mappingId).max(40) });
const runtimeSchema = z.strictObject({ capability_id: capability, configured: z.boolean(), sources: z.array(z.strictObject({ source_identity: z.string().min(1).max(500), role: z.string(), version: z.string().max(300).nullable() })).max(20), budgets: z.array(z.strictObject({ name: z.string(), value: z.number().int().nonnegative(), unit: z.enum(["bytes", "rows", "seconds", "attempts_per_day", "items"]) })).max(20), runs: z.array(z.strictObject({ run_id: z.string().min(1).max(200), store: z.string(), started_at: datetime, status: z.enum(["running", "succeeded", "failed"]), code: code.nullable(), retained_bytes: z.number().int().nonnegative().nullable() })).max(20), run_store_shared_with: z.array(capability).max(capabilityIds.length), contracts: z.array(z.strictObject({ mapping_id: mappingId, contract_sha256: hash, kind: z.enum(["projection_mapping", "source_extension", "source_semantic_contract"]), status: z.string(), used: z.boolean() })).max(40), gates: z.array(gateSchema).max(4), observed_at: datetime, index_sha256: hash, geo_refresh: geoRefreshSchema.optional() });
export const decisionSchema = z.strictObject({ schema_version: z.literal("capability-decision/1"), capability_id: capability, revision: z.number().int().positive(), action: z.enum(["quarantine", "withdraw", "restore"]), state: z.enum(["active", "quarantined", "withdrawn"]), reason: z.string().min(10).max(2000), customer_message: z.string().min(10).max(300), gate_snapshot: z.array(gateSchema).max(4), index_sha256: hash.nullable(), decided_by: id, decided_by_tenant: id, decided_at: datetime, previous_sha256: hash.nullable(), sha256: hash });
const operationsSchema = z.strictObject({ binding: bindingSchema, serving: servingSchema, runtime: runtimeSchema.nullable(), runtime_error: code.nullable(), semantic_gate: gateSchema });
const pageSchema = z.strictObject({ items: z.array(operationsSchema).max(capabilityIds.length), index_available: z.boolean(), generated_at: datetime });
const affectedSchema = z.strictObject({ kind: z.enum(["case", "report", "watch"]), item_id: id, case_id: id, case_revision: z.number().int().positive().nullable(), capability_id: capability, serving_state: serving, report_status: z.string().max(40).nullable(), since: datetime.nullable() });
const buyerSchemaFailure = z.strictObject({
  capability_id: z.literal("buyer_discovery"), source_id: z.enum(["9sue-ezhx", "p6dx-8zbt", "jbjy-vk9h"]),
  producer_version: z.string().min(1).max(100), expected_schema_sha256: hash,
  category: z.literal("required_metadata_schema"), code: z.literal("BUYER_SCHEMA_CHANGED"),
  observation_id: z.string().min(1).max(200), observed_schema_sha256: hash, response_sha256: hash, observed_at: datetime,
});
const directorySchemaFailure = buyerSchemaFailure.extend({ capability_id: z.literal("company_directory"), source_id: z.literal("www.datos.gov.co:6cat-2gcs"), producer_version: z.literal("supersoc-company-directory/1"), code: z.literal("DIRECTORY_SCHEMA_DRIFT") });
const revisionId = z.string().regex(/^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}$/);
const geoFailure = z.strictObject({
  capability_id: z.enum(capabilityIds.filter((value): value is Extract<typeof capabilityIds[number], `geo:${string}`> => value.startsWith("geo:"))),
  source_id: z.string().min(1).max(200), producer_version: z.literal("retained-city-geo/1"),
  expected_schema_sha256: hash, revision_id: revisionId, manifest_sha256: hash,
  category: z.literal("retained_artifact_integrity"), code: z.literal("GEO_ARTIFACT_DIGEST_MISMATCH"),
  observation_id: z.string().min(1).max(200), observed_at: datetime,
  evidence: z.strictObject({ layer_id: z.string(), revision_id: revisionId, spec_sha256: hash, manifest_sha256: hash,
    artifact: z.enum(["features.parquet", "tiles.mbtiles"]), expected_sha256: hash, observed_sha256: hash, bytes: z.number().int().nonnegative() }),
}).refine(value => value.source_id === `${value.capability_id}:${value.revision_id}`
  && value.evidence.layer_id === value.capability_id.slice(4) && value.evidence.revision_id === value.revision_id
  && value.evidence.spec_sha256 === value.expected_schema_sha256 && value.evidence.manifest_sha256 === value.manifest_sha256
  && value.evidence.expected_sha256 !== value.evidence.observed_sha256, "GEO_INCIDENT_EVIDENCE_INVALID");
const schemaFailure = z.discriminatedUnion("capability_id", [buyerSchemaFailure, directorySchemaFailure, geoFailure]);
export const schemaIncident = z.strictObject({ incident_id: z.string().min(1).max(200), first_observation: schemaFailure, recorded_at: datetime, sha256: hash });
const activeIncident = z.strictObject({ incident: schemaIncident, latest_observation: schemaFailure });
const detailSchema = operationsSchema.extend({ schema_incidents: z.array(activeIncident).max(20).default([]), schema_incident_snapshot_sha256: hash.nullable().default(null), decisions: z.array(decisionSchema).max(10), impact: z.strictObject({ capability_id: capability, surfaces: z.array(z.string()).max(8), evidence_kinds: z.array(z.string()).max(4), watches_depend: z.boolean(), unaffected_capabilities: z.array(capability).max(capabilityIds.length), tenant_work: z.enum(["visible", "requires_case_read"]), tenant_cases: z.number().int().nonnegative().nullable(), tenant_reports: z.number().int().nonnegative().nullable(), tenant_watches: z.number().int().nonnegative().nullable(), tenant_counts_capped: z.boolean(), tenant_sample: z.array(affectedSchema).max(20) }) });
const facetsSchema = z.strictObject({ grain: z.string().max(2000).nullable(), units: z.array(z.strictObject({ field: z.string(), target: z.string(), unit: z.string().nullable() })).max(60), universe: z.array(z.string()).max(20), crosswalk: z.array(z.string()).max(20), partition: z.array(z.string()).max(20), time_basis: z.array(z.string()).max(20), evidence: z.array(z.strictObject({ label: z.string(), url: z.string().nullable(), sha256: hash.nullable() })).max(20), warnings: z.array(z.string()).max(40) });
const contractSchema = z.strictObject({ mapping_id: mappingId, kind: z.enum(["projection_mapping", "source_extension", "source_semantic_contract"]), source_identity: z.string().min(1).max(500), status: z.string(), contract_sha256: hash, facets: facetsSchema, used_by: z.array(capability).max(capabilityIds.length) });
export const meaningDecisionSchema = z.strictObject({ schema_version: z.literal("meaning-decision/1"), mapping_id: mappingId, revision: z.number().int().positive(), decision: z.enum(["approve", "reject"]), contract_sha256: hash, rationale: z.string().min(10).max(2000), evidence_checked: z.array(facet).min(1).max(6), affected_capabilities: z.array(capability).max(capabilityIds.length), scope_statement: z.string(), decided_by: id, decided_by_tenant: id, decided_at: datetime, previous_sha256: hash.nullable(), sha256: hash });
const reviewSchema = z.strictObject({ contract: contractSchema, decision: meaningDecisionSchema.nullable(), decision_state: z.enum(["undecided", "approved", "rejected", "stale"]) });
const reviewPageSchema = z.strictObject({ items: z.array(reviewSchema).max(250), ontology_version: hash, generated_at: z.string() });
const meaningDetailSchema = reviewSchema.extend({ raw_contract: z.record(z.string(), z.unknown()), history: z.array(meaningDecisionSchema).max(20), impact: z.strictObject({ mapping_id: mappingId, used_by: z.array(capability).max(capabilityIds.length), reject_blocks: z.array(capability).max(capabilityIds.length), serving: z.array(servingSchema).max(capabilityIds.length), tenant_work: z.enum(["visible", "requires_case_read"]), tenant_cases: z.number().int().nonnegative().nullable(), tenant_reports: z.number().int().nonnegative().nullable(), tenant_watches: z.number().int().nonnegative().nullable(), tenant_counts_capped: z.boolean() }) });
export type CapabilityOperations = z.infer<typeof operationsSchema>;
export type CapabilityDetail = z.infer<typeof detailSchema>;
export type CapabilityDecision = z.infer<typeof decisionSchema>;
export type MeaningReview = z.infer<typeof reviewSchema>;
export type MeaningDetail = z.infer<typeof meaningDetailSchema>;
export type MeaningDecision = z.infer<typeof meaningDecisionSchema>;
export type Facet = z.infer<typeof facet>;
export type CapabilityCommand = { incident_snapshot_sha256?: string; expected_revision: number | null; action: "quarantine" | "withdraw" | "restore"; reason: string; customer_message: string };
export type MeaningCommand = { mapping_id: string; contract_sha256: string; expected_revision: number | null; decision: "approve" | "reject"; rationale: string; evidence_checked: Facet[] };

export const servingLabels = { active: "Habilitada", quarantined: "En cuarentena", withdrawn: "Retirada", blocked_by_meaning_review: "Bloqueada por revisión de significado" } as const;
export const gateLabels = { schema: "Esquema", semantic: "Significado", freshness: "Frescura", budget: "Presupuesto de fuente" } as const;
export const gateStateLabels = { passed: "Cumple", attention: "Requiere atención", failed: "Falla", not_evaluated: "Sin evaluar" } as const;
export const actionLabels = { quarantine: "Poner en cuarentena", withdraw: "Retirar", restore: "Restablecer" } as const;
export const facetLabels: Record<Facet, string> = { unit: "Unidades", grain: "Granularidad", universe: "Universo", crosswalk: "Correspondencias y cruces", partition: "Partición", time_basis: "Base temporal" };
export const decisionStateLabels = { undecided: "Sin decisión de un custodio", approved: "Aprobado para este contenido", rejected: "Rechazado", stale: "El contenido cambió desde la decisión" } as const;
export const unitLabels = { bytes: "bytes", rows: "filas", seconds: "segundos", attempts_per_day: "lecturas por día", items: "grupos" } as const;
export const budgetLabels: Record<string, string> = { max_response_bytes: "Tamaño máximo por respuesta", max_source_bytes: "Tamaño máximo por fuente", max_bytes: "Tamaño máximo de la publicación", max_rows: "Filas máximas", max_groups: "Grupos máximos por resultado", retention_seconds: "Vigencia de una lectura retenida", storage_budget: "Almacenamiento de evidencia", daily_attempt_ceiling: "Lecturas nuevas por día", source_timeout: "Tiempo máximo por fuente", check_timeout: "Tiempo máximo de la verificación", fill_timeout: "Tiempo máximo de una lectura", refresh_timeout: "Tiempo máximo de actualización", rues_max_rows: "Filas máximas de RUES", rues_max_bytes: "Tamaño máximo de RUES", rues_refresh_timeout: "Tiempo máximo de actualización de RUES", stale_transport_fallback: "Uso de la última lectura si falla el transporte", max_artifact_bytes: "Tamaño máximo por archivo", max_release_bytes: "Tamaño máximo de la publicación" };
/** Registry status in business words; the literal status stays visible as a secondary code. */
export function originStatusLabel(status: string) {
  if (status === "validated_source_scope") return "Reglas validadas en un alcance";
  if (status === "blocked") return "Uso bloqueado en origen";
  if (status === "review_only") return "Pendiente de revisión";
  if (status === "rejected") return "Rechazado en origen";
  if (status.startsWith("executable")) return "Proyección ejecutable acotada, sin aprobación global";
  if (status.startsWith("scoped_source_observation")) return "Observación acotada; revisión principal pendiente";
  return "Estado declarado en el registro";
}
export const evidenceLabels: Record<string, string> = { screening: "verificaciones en listas", directory: "observaciones de directorio", procurement: "registros de compra pública", survey: "estimaciones publicadas", market: "análisis territoriales retenidos" };
export function formatBound(value: number, unit: keyof typeof unitLabels) {
  if (unit === "seconds" && value >= 3600 && value % 3600 === 0) return `${new Intl.NumberFormat("es-CO").format(value / 3600)} h`;
  if (unit === "bytes" && value >= 1024 * 1024) return `${new Intl.NumberFormat("es-CO", { maximumFractionDigits: 1 }).format(value / (1024 * 1024))} MiB`;
  return `${new Intl.NumberFormat("es-CO").format(value)} ${unitLabels[unit]}`;
}

async function verified<T extends { sha256: string }>(value: T, message: string) {
  const { sha256, ...payload } = value;
  if (await canonicalHash(payload) !== sha256) throw new Error(message);
  return value;
}
export const verifyDecision = (raw: unknown) => verified(decisionSchema.parse(raw), "CAPABILITY_DECISION_INTEGRITY_INVALID");
export const verifyMeaningDecision = (raw: unknown) => verified(meaningDecisionSchema.parse(raw), "MEANING_DECISION_INTEGRITY_INVALID");

/** Revalidation removes prior authority immediately; only the latest read may render. */
export async function readCurrentSource<T>(epoch: { current: number }, read: () => Promise<T>, view: {
  pending: () => void; ready: (value: T) => void; failed: (error: unknown) => void;
}) {
  const current = ++epoch.current;
  view.pending();
  try {
    const value = await read();
    if (epoch.current !== current) return false;
    view.ready(value);
    return true;
  } catch (error) {
    if (epoch.current !== current) return false;
    view.failed(error);
    throw error;
  }
}

async function verifyOperationScope(value: CapabilityOperations, expected: string) {
  if (value.binding.capability_id !== expected || value.serving.capability_id !== expected
    || (value.runtime !== null && value.runtime.capability_id !== expected)) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  await verifyGeoRefresh(expected, value.runtime?.geo_refresh, value.runtime?.sources.map(source => source.source_identity));
}
export async function capabilityPage(token: string) {
  const page = pageSchema.parse(await operationsRequest(token, "/v1/source-operations/capabilities"));
  if (page.items.map(item => item.binding.capability_id).join() !== capabilityIds.join()) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  await Promise.all(page.items.map(item => verifyOperationScope(item, item.binding.capability_id)));
  return page;
}
export async function capabilityDetail(token: string, capabilityId: string) {
  const value = detailSchema.parse(await operationsRequest(token, `/v1/source-operations/capabilities/${capability.parse(capabilityId)}`));
  await verifyOperationScope(value, capabilityId);
  if (value.impact.capability_id !== capabilityId) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  await Promise.all(value.decisions.map(verifyDecision));
  await Promise.all(value.schema_incidents.map(async item => {
    await verified(item.incident, "SOURCE_INCIDENT_INTEGRITY_INVALID");
    const fingerprint = (observation: z.infer<typeof schemaFailure>) => {
      if (observation.category === "retained_artifact_integrity") {
        const { observation_id: _id, observed_at: _at, ...binding } = observation;
        return canonicalHash(binding);
      }
      const { observation_id: _id, response_sha256: _response, observed_at: _at, ...binding } = observation;
      return canonicalHash(binding);
    };
    if (await fingerprint(item.incident.first_observation) !== await fingerprint(item.latest_observation)) throw new Error("SOURCE_INCIDENT_INTEGRITY_INVALID");
  }));
  if (new Set(value.schema_incidents.map(item => item.incident.incident_id)).size !== value.schema_incidents.length
    || value.schema_incidents.some(item => item.incident.first_observation.capability_id !== capabilityId || item.latest_observation.capability_id !== capabilityId)
    || (value.schema_incident_snapshot_sha256 !== null && await canonicalHash(value.schema_incidents) !== value.schema_incident_snapshot_sha256)
    || (value.schema_incidents.length > 0 && value.schema_incident_snapshot_sha256 === null)) throw new Error("SOURCE_INCIDENT_INTEGRITY_INVALID");
  if (value.binding.capability_id !== capabilityId || value.decisions.some(item => item.capability_id !== capabilityId)) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  return value;
}
export async function meaningPage(token: string) {
  const page = reviewPageSchema.parse(await operationsRequest(token, "/v1/source-operations/meaning"));
  await Promise.all(page.items.flatMap(item => item.decision ? [verifyMeaningDecision(item.decision)] : []));
  return page;
}
export async function meaningDetail(token: string, mapping: string) {
  const value = meaningDetailSchema.parse(await operationsRequest(token, `/v1/source-operations/meaning/contract?${new URLSearchParams({ mapping_id: mappingId.parse(mapping) })}`));
  if (value.contract.mapping_id !== mapping || await canonicalHash(value.raw_contract) !== value.contract.contract_sha256) throw new Error("MEANING_CONTRACT_INTEGRITY_INVALID");
  await Promise.all(value.history.map(verifyMeaningDecision));
  return value;
}

const storageKey = (actor: string) => `cpdi-source-operation:${actor}`;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest: hash, subject: z.string().min(1).max(300), action: z.enum(["capability", "meaning"]) });
type SourceMarker = z.infer<typeof markerSchema>;
type CurrentSourceEditor = () => boolean;
export function pendingSourceOperation(actor: string) { const raw = sessionStorage.getItem(storageKey(actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
function requireCurrent(current: CurrentSourceEditor) { if (!current()) throw new Error("SOURCE_OPERATION_SCOPE_CHANGED"); }
function clearExactMarker(actor: string, marker: SourceMarker, current: CurrentSourceEditor) {
  requireCurrent(current);
  const pending = pendingSourceOperation(actor);
  if (pending && pending.key === marker.key && pending.digest === marker.digest && pending.subject === marker.subject && pending.action === marker.action) sessionStorage.removeItem(storageKey(actor));
}
function correctableFirstRefusal(error: unknown) {
  if (!(error instanceof OperationsRequestError) || error.status === 401 || error.status === 403) return false;
  if (!(error.status >= 400 && error.status < 500) && !(error.status === 503 && error.code === "CAPABILITY_SCHEMA_PROBE_FAILED")) return false;
  return /^(?:CAPABILITY_(?:VERSION_CONFLICT|TRANSITION_INVALID|MEANING_REJECTED|GATE_FAILED|RESTORE_EVIDENCE_REQUIRED|INCIDENT_CHANGED|SCHEMA_PROBE_FAILED)|MEANING_(?:CONTRACT_CHANGED|VERSION_CONFLICT|DECISION_UNCHANGED|CONTRACT_NOT_FOUND)|REQUEST_VALIDATION_FAILED)$/.test(error.code);
}
async function submit<T>(token: string, actor: string, marker: SourceMarker, path: string, body: unknown, verify: (raw: unknown) => Promise<T>, isCurrent: CurrentSourceEditor) {
  requireCurrent(isCurrent);
  const pending = pendingSourceOperation(actor);
  if (pending && (pending.digest !== marker.digest || pending.subject !== marker.subject || pending.action !== marker.action)) throw new Error("SOURCE_OPERATION_RECONCILE_REQUIRED");
  const current = pending ?? marker;
  sessionStorage.setItem(storageKey(actor), JSON.stringify(current));
  try {
    const raw = await operationsRequest(token, path, body, current.key);
    requireCurrent(isCurrent);
    const saved = await verify(raw);
    requireCurrent(isCurrent);
    return { saved, marker: current };
  } catch (error) {
    // A refused retry does not prove what happened to the earlier request.
    if (!pending && isCurrent() && correctableFirstRefusal(error)) clearExactMarker(actor, current, isCurrent);
    throw error;
  }
}
/** The server re-derives the gate evidence; the client never supplies it. */
export async function decideCapability(token: string, actor: string, capabilityId: string, input: CapabilityCommand, isCurrent: CurrentSourceEditor = () => true) {
  requireCurrent(isCurrent);
  const body = { ...input, reason: input.reason.trim(), customer_message: input.customer_message.trim() };
  const subject = capability.parse(capabilityId), digest = await canonicalHash({ action: "capability", subject, body });
  requireCurrent(isCurrent);
  const { saved, marker } = await submit(token, actor, { key: crypto.randomUUID(), digest, subject, action: "capability" }, `/v1/source-operations/capabilities/${subject}/decisions`, body, verifyDecision, isCurrent);
  if (saved.capability_id !== subject || saved.decided_by !== actor || saved.action !== body.action || saved.revision !== (body.expected_revision ?? 0) + 1) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  requireCurrent(isCurrent);
  const reopened = (await capabilityDetail(token, subject)).decisions.find(item => item.revision === saved.revision);
  requireCurrent(isCurrent);
  if (reopened?.sha256 !== saved.sha256) throw new Error("SOURCE_OPERATIONS_READBACK_MISMATCH");
  clearExactMarker(actor, marker, isCurrent); return saved;
}
export async function decideMeaning(token: string, actor: string, input: MeaningCommand, isCurrent: CurrentSourceEditor = () => true) {
  requireCurrent(isCurrent);
  const body = { ...input, rationale: input.rationale.trim(), evidence_checked: [...new Set(input.evidence_checked)].sort() };
  const digest = await canonicalHash({ action: "meaning", body });
  requireCurrent(isCurrent);
  const { saved, marker } = await submit(token, actor, { key: crypto.randomUUID(), digest, subject: mappingId.parse(body.mapping_id), action: "meaning" }, "/v1/source-operations/meaning/decisions", body, verifyMeaningDecision, isCurrent);
  if (saved.mapping_id !== body.mapping_id || saved.decided_by !== actor || saved.decision !== body.decision || saved.contract_sha256 !== body.contract_sha256 || saved.revision !== (body.expected_revision ?? 0) + 1) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  requireCurrent(isCurrent);
  const reopened = (await meaningDetail(token, body.mapping_id)).history.find(item => item.revision === saved.revision);
  requireCurrent(isCurrent);
  if (reopened?.sha256 !== saved.sha256) throw new Error("SOURCE_OPERATIONS_READBACK_MISMATCH");
  clearExactMarker(actor, marker, isCurrent); return saved;
}
export async function reconcileSourceOperation(token: string, actor: string, isCurrent: CurrentSourceEditor = () => true) {
  requireCurrent(isCurrent);
  const pending = pendingSourceOperation(actor); if (!pending) throw new Error("SOURCE_OPERATION_PENDING_REQUIRED");
  const raw = await operationsRequest(token, `/v1/source-operation-receipts/${pending.key}?request_sha256=${pending.digest}`);
  requireCurrent(isCurrent);
  const saved = pending.action === "capability" ? await verifyDecision(raw) : await verifyMeaningDecision(raw);
  requireCurrent(isCurrent);
  const subject = "capability_id" in saved ? saved.capability_id : saved.mapping_id;
  if (subject !== pending.subject || saved.decided_by !== actor) throw new Error("SOURCE_OPERATIONS_SCOPE_MISMATCH");
  clearExactMarker(actor, pending, isCurrent); return saved;
}
