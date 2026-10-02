import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { OperationsRequestError, operationsRequest } from "./operations-client";
import { schemaIncident } from "./source-operations";

const hash = z.string().regex(/^[a-f0-9]{64}$/), time = z.string().datetime({ offset: true });
const id = z.string().min(1).max(200).regex(/^[A-Za-z0-9._:-]+$/);
const binding = z.strictObject({ capability_id: z.literal("company_directory"), source_id: z.literal("www.datos.gov.co:6cat-2gcs"), producer_version: z.literal("supersoc-company-directory/1"), expected_schema_sha256: hash });
const admissionSchema = binding.extend({ schema_version: z.literal("directory-schema-probe-admission/1"), operation_key_sha256: hash, request_sha256: hash, tenant_id: id, principal_id: id, incident_snapshot_sha256: hash.nullable(), admitted_at: time, lease_expires_at: time, sha256: hash });
const resultSchema = z.strictObject({ schema_version: z.literal("directory-schema-probe-result/1"), admission_sha256: hash, state: z.enum(["verified", "drift", "failed", "interrupted"]), proof: binding.extend({ response_sha256: hash, observed_at: time }).nullable(), incident: schemaIncident.nullable(), error_code: z.string().regex(/^[A-Z][A-Z0-9_]{2,100}$/).nullable(), completed_at: time, sha256: hash });
const probeSchema = z.strictObject({ admission: admissionSchema, result: resultSchema.nullable(), lease_expired: z.boolean() });
const markerSchema = z.strictObject({ key: z.string().uuid() });
const base = "/v1/source-operations/company-directory/schema-probes";
export type DirectoryProbe = z.infer<typeof probeSchema>;
export type ProbeSession = { token: string; tenant: string; actor: string };
const storageKey = (session: ProbeSession) => `cpdi-directory-schema:${encodeURIComponent(session.tenant)}:${encodeURIComponent(session.actor)}`;
export function pendingDirectoryProbe(session: ProbeSession) { const value = sessionStorage.getItem(storageKey(session)); return value ? markerSchema.parse(JSON.parse(value)) : null; }
function current(active: () => boolean) { if (!active()) throw new Error("SOURCE_PROBE_SESSION_CHANGED"); }
function clear(session: ProbeSession, marker: z.infer<typeof markerSchema>, active: () => boolean) { current(active); if (sessionStorage.getItem(storageKey(session)) === JSON.stringify(marker)) sessionStorage.removeItem(storageKey(session)); }
async function hashed(value: { sha256: string }) { const { sha256, ...payload } = value; if (await canonicalHash(payload) !== sha256) throw new Error("SOURCE_PROBE_RECEIPT_INVALID"); }
export async function verifyDirectoryProbe(raw: unknown, session: ProbeSession, key: string): Promise<DirectoryProbe> {
  const value = probeSchema.parse(raw), a = value.admission, r = value.result;
  await hashed(a);
  const contract = binding.parse({ capability_id: a.capability_id, source_id: a.source_id, producer_version: a.producer_version, expected_schema_sha256: a.expected_schema_sha256 });
  if (a.tenant_id !== session.tenant || a.principal_id !== session.actor || a.operation_key_sha256 !== await canonicalHash(key) || a.incident_snapshot_sha256 !== null || a.request_sha256 !== await canonicalHash({ binding: contract, incident_snapshot_sha256: null }) || Date.parse(a.lease_expires_at) <= Date.parse(a.admitted_at)) throw new Error("SOURCE_PROBE_RECEIPT_INVALID");
  if (r) {
    await hashed(r); if (r.incident) await hashed(r.incident);
    const observation = r.proof ?? r.incident?.first_observation;
    if (r.admission_sha256 !== a.sha256 || Date.parse(r.completed_at) < Date.parse(a.admitted_at) || value.lease_expired || (r.state === "verified") !== Boolean(r.proof) || (r.state === "drift") !== Boolean(r.incident) || ["failed", "interrupted"].includes(r.state) !== Boolean(r.error_code) || observation && (observation.capability_id !== a.capability_id || observation.source_id !== a.source_id || observation.producer_version !== a.producer_version || observation.expected_schema_sha256 !== a.expected_schema_sha256 || Date.parse(observation.observed_at) > Date.parse(r.completed_at)) || r.proof && Date.parse(r.proof.observed_at) < Date.parse(a.admitted_at)) throw new Error("SOURCE_PROBE_RECEIPT_INVALID");
  }
  return value;
}
async function finish(raw: unknown, session: ProbeSession, marker: z.infer<typeof markerSchema>, active: () => boolean) {
  const returned = await verifyDirectoryProbe(raw, session, marker.key); current(active);
  const readback = await verifyDirectoryProbe(await operationsRequest(session.token, `${base}/${marker.key}`), session, marker.key); current(active);
  if (returned.admission.sha256 !== readback.admission.sha256 || returned.result && returned.result.sha256 !== readback.result?.sha256) throw new Error("SOURCE_PROBE_READBACK_INVALID");
  if (readback.result) clear(session, marker, active);
  return readback;
}
async function send(session: ProbeSession, marker: z.infer<typeof markerSchema>, active: () => boolean, reconcile: boolean) {
  current(active);
  let raw: unknown;
  try { raw = await operationsRequest(session.token, reconcile ? `${base}/${marker.key}/reconcile` : base, {}, marker.key); }
  catch (error) {
    if (active() && error instanceof OperationsRequestError && /^(?:SOURCE_PROBE_(?:ACTIVE|COOLDOWN|BUDGET|BOUND)|SOURCE_MONITOR_UNAVAILABLE|REQUEST_VALIDATION_FAILED)$/.test(error.code)) {
      try { await operationsRequest(session.token, `${base}/${marker.key}`); }
      catch (readError) { if (readError instanceof OperationsRequestError && readError.status === 404 && readError.code === "SOURCE_PROBE_NOT_FOUND") clear(session, marker, active); }
    }
    throw error;
  }
  return finish(raw, session, marker, active);
}
export async function startDirectoryProbe(session: ProbeSession, active: () => boolean) {
  current(active);
  if (pendingDirectoryProbe(session)) throw new Error("SOURCE_PROBE_RECONCILE_REQUIRED");
  const marker = { key: crypto.randomUUID() };
  // No await separates admission from the marker check/write in this tab.
  sessionStorage.setItem(storageKey(session), JSON.stringify(marker));
  return send(session, marker, active, false);
}
export async function recoverDirectoryProbe(session: ProbeSession, active: () => boolean, retry = false) {
  current(active); const marker = pendingDirectoryProbe(session);
  if (!marker) throw new Error("SOURCE_PROBE_PENDING_REQUIRED");
  return send(session, marker, active, !retry);
}
