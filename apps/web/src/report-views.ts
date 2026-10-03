import { z } from "zod";
import { canonicalHash, canonicalJson } from "./opportunities";
import { privateCaseRequest, PrivateRequestError } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const fieldId = z.string().max(200).regex(/^(?:scope\.[a-z_]+|decision|owner|note|checks|tasks|qualification|shortlist|commercial_assessments|relationship_assertions|renewal_reviews|evidence:[A-Za-z0-9._:-]+)$/);
const field = z.strictObject({ field_id: fieldId, label: z.string().min(1).max(300), value: z.json(), context: z.string().min(1).max(500) });
const binding = z.strictObject({ tenant_id: id, case_id: id, case_revision: z.number().int().positive(), work_sha256: digest, report_id: id, report_version: z.number().int().nonnegative(), input_sha256: digest, template_code: z.string(), template_version: z.number().int().positive(), template_sha256: digest, cutoff: z.string().datetime({ offset: true }) });
export const retainedViewSchema = z.strictObject({ schema_version: z.literal("retained-report-view/1"), binding, title: z.string(), author: z.string(), reviewer: z.string().nullable(), caveats: z.array(z.string()), fields: z.array(field).max(100), derivative: z.boolean(), parent_report_id: id.nullable(), sha256: digest });
export const redactionPreviewSchema = z.strictObject({ schema_version: z.literal("report-redaction-preview/1"), parent: binding, fields: z.array(field).min(1).max(100), omitted_fields: z.number().int().nonnegative(), policy_sha256: digest, mandatory_caveats: z.array(z.string()), sha256: digest });
export const derivativeSchema = z.strictObject({ schema_version: z.literal("report-derivative/1"), report_id: id, parent: binding, field_ids: z.array(fieldId).min(1).max(100), policy_sha256: digest, preview_sha256: digest, created_by: id, created_at: z.string().datetime({ offset: true }), operation_key_sha256: digest, request_sha256: digest, sha256: digest });
export type RetainedView = z.infer<typeof retainedViewSchema>;
export type RedactionPreview = z.infer<typeof redactionPreviewSchema>;
export type ReportDerivative = z.infer<typeof derivativeSchema>;
export type ReportScope = { tenant: string; actor: string; caseId: string };
export type ReportSelection = { reportId: string; version: number; revision: number };
export type CurrentRequest = () => boolean;
function current(check: CurrentRequest) { if (!check()) throw new Error("REPORT_REQUEST_SUPERSEDED"); }
async function hashed<T extends { sha256: string }>(value: T): Promise<T> {
  const { sha256, ...body } = value;
  if (await canonicalHash(body) !== sha256) throw new Error("REPORT_VIEW_INTEGRITY_INVALID");
  return value;
}
function uniqueFields(ids: string[]) { if (ids.length !== new Set(ids).size) throw new Error("REPORT_FIELD_DUPLICATE"); }
function scoped(value: z.infer<typeof binding>, scope: ReportScope) {
  if (value.tenant_id !== scope.tenant || value.case_id !== scope.caseId) throw new Error("REPORT_VIEW_SCOPE_MISMATCH");
}
const policyHash = (ids: string[]) => canonicalHash({ schema_version: "report-redaction-policy/1", field_ids: ids });
export async function readRetainedReport(token: string, scope: ReportScope, selected: ReportSelection, check: CurrentRequest): Promise<RetainedView> {
  id.parse(scope.caseId); id.parse(selected.reportId); current(check);
  const value = await hashed(retainedViewSchema.parse(await privateCaseRequest(token, `/v1/workflows/${scope.caseId}/reports/${selected.reportId}/view?version=${selected.version}`)));
  scoped(value.binding, scope); uniqueFields(value.fields.map(item => item.field_id));
  if (value.binding.report_id !== selected.reportId || value.binding.report_version !== selected.version || value.binding.case_revision !== selected.revision || value.derivative !== (value.parent_report_id !== null) || value.binding.template_code !== (value.derivative ? "case_workflow_redacted_v1" : "case_workflow_v1") || value.binding.template_version !== 1) throw new Error("REPORT_VIEW_SCOPE_MISMATCH");
  current(check); return value;
}
export function compareRetainedReports(left: RetainedView, right: RetainedView) {
  if (left.binding.tenant_id !== right.binding.tenant_id || left.binding.case_id !== right.binding.case_id || left.binding.report_id === right.binding.report_id) throw new Error("REPORT_COMPARISON_SCOPE_INVALID");
  const a = new Map(left.fields.map(item => [item.field_id, item])), b = new Map(right.fields.map(item => [item.field_id, item]));
  return [...new Set([...a.keys(), ...b.keys()])].sort().map(field_id => {
    const before = a.get(field_id), after = b.get(field_id);
    return { field_id, label: (before ?? after)!.label, before, after, change: !before ? "only_right" : !after ? "only_left" : canonicalJson(before.value) === canonicalJson(after.value) ? "same" : "changed" };
  });
}
export async function previewRedaction(token: string, scope: ReportScope, view: RetainedView, ids: string[], check: CurrentRequest) {
  current(check); scoped(view.binding, scope); uniqueFields(ids);
  if (view.derivative || !ids.length || ids.some(value => !view.fields.some(item => item.field_id === value))) throw new Error("REPORT_FIELD_SELECTION_INVALID");
  const body = { parent_version: view.binding.report_version, parent_input_sha256: view.binding.input_sha256, field_ids: [...ids].sort() };
  const preview = await hashed(redactionPreviewSchema.parse(await privateCaseRequest(token, `/v1/workflows/${scope.caseId}/reports/${view.binding.report_id}/redaction-preview`, body, crypto.randomUUID())));
  if (canonicalJson(preview.parent) !== canonicalJson(view.binding) || canonicalJson(preview.fields.map(item => item.field_id)) !== canonicalJson(body.field_ids) || preview.policy_sha256 !== await policyHash(body.field_ids) || preview.omitted_fields !== view.fields.length - body.field_ids.length || preview.fields.some(item => canonicalJson(item) !== canonicalJson(view.fields.find(candidate => candidate.field_id === item.field_id)))) throw new Error("REPORT_PREVIEW_SCOPE_MISMATCH");
  current(check); return preview;
}
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, parent: binding, field_ids: z.array(fieldId).min(1).max(100), preview_sha256: digest });
type Marker = z.infer<typeof markerSchema>;
const storageKey = (scope: ReportScope) => `cpdi.report-derivative.v1:${JSON.stringify([id.parse(scope.tenant), id.parse(scope.actor), id.parse(scope.caseId)])}`;
export function pendingDerivative(scope: ReportScope): Marker | null {
  const raw = sessionStorage.getItem(storageKey(scope));
  if (!raw) return null;
  const value = markerSchema.parse(JSON.parse(raw)); scoped(value.parent, scope); return value;
}
function bodyFor(marker: Pick<Marker, "parent" | "field_ids" | "preview_sha256">) { return { parent_version: marker.parent.report_version, parent_input_sha256: marker.parent.input_sha256, field_ids: marker.field_ids, preview_sha256: marker.preview_sha256 }; }
const requestHash = (scope: ReportScope, marker: Pick<Marker, "parent" | "field_ids" | "preview_sha256">) => canonicalHash({ action: "report_derivative", case_id: scope.caseId, parent_report_id: marker.parent.report_id, body: bodyFor(marker) });
async function validateReceipt(payload: unknown, scope: ReportScope, marker: Marker) {
  const value = await hashed(derivativeSchema.parse(payload)); scoped(value.parent, scope);
  if (value.created_by !== scope.actor || canonicalJson(value.parent) !== canonicalJson(marker.parent) || canonicalJson(value.field_ids) !== canonicalJson(marker.field_ids) || value.preview_sha256 !== marker.preview_sha256 || value.request_sha256 !== marker.digest || value.request_sha256 !== await requestHash(scope, marker) || value.operation_key_sha256 !== await canonicalHash(marker.key) || value.policy_sha256 !== await policyHash(marker.field_ids) || value.report_id === marker.parent.report_id) throw new Error("REPORT_DERIVATIVE_SCOPE_MISMATCH");
  return value;
}
async function readback(token: string, scope: ReportScope, marker: Marker, payload: unknown, check: CurrentRequest) {
  const saved = await validateReceipt(payload, scope, marker); current(check);
  const reopened = await validateReceipt(await privateCaseRequest(token, `/v1/report-derivatives/${saved.report_id}`), scope, marker);
  if (reopened.sha256 !== saved.sha256) throw new Error("REPORT_DERIVATIVE_READBACK_MISMATCH");
  current(check);
  if (sessionStorage.getItem(storageKey(scope)) === JSON.stringify(marker)) sessionStorage.removeItem(storageKey(scope));
  return reopened;
}
export async function recoverDerivative(token: string, scope: ReportScope, check: CurrentRequest) {
  const marker = pendingDerivative(scope); if (!marker) throw new Error("REPORT_PENDING_REQUIRED"); current(check);
  return readback(token, scope, marker, await privateCaseRequest(token, `/v1/report-derivative-operations/${marker.key}?request_sha256=${marker.digest}`), check);
}
async function submit(token: string, scope: ReportScope, marker: Marker, check: CurrentRequest) {
  current(check);
  let response: unknown;
  try { response = await privateCaseRequest(token, `/v1/workflows/${scope.caseId}/reports/${marker.parent.report_id}/derivatives`, bodyFor(marker), marker.key); }
  catch (error) {
    current(check);
    // Only explicit validation plus an authorized absent receipt proves non-admission.
    if (error instanceof PrivateRequestError && [400, 409, 422].includes(error.status) && /^(?:REPORT_VIEW_VERSION_CONFLICT|REPORT_REDACTION_PREVIEW_CHANGED|REPORT_REDACTION_BINDING_INVALID|REPORT_REDACTION_FIELD_INVALID|REPORT_VIEW_UNSUPPORTED|REQUEST_VALIDATION_FAILED)$/.test(error.message)) {
      try { return await recoverDerivative(token, scope, check); }
      catch (readError) {
        current(check);
        if (readError instanceof PrivateRequestError && readError.status === 404 && readError.message === "REPORT_DERIVATIVE_OPERATION_NOT_FOUND" && sessionStorage.getItem(storageKey(scope)) === JSON.stringify(marker)) sessionStorage.removeItem(storageKey(scope));
      }
    }
    throw error;
  }
  return readback(token, scope, marker, response, check);
}
export async function createDerivative(token: string, scope: ReportScope, preview: RedactionPreview, check: CurrentRequest) {
  current(check); scoped(preview.parent, scope); await hashed(redactionPreviewSchema.parse(preview));
  const fields = preview.fields.map(item => item.field_id); uniqueFields(fields);
  if (canonicalJson(fields) !== canonicalJson([...fields].sort()) || preview.policy_sha256 !== await policyHash(fields)) throw new Error("REPORT_PREVIEW_SCOPE_MISMATCH");
  const value = { parent: preview.parent, field_ids: fields, preview_sha256: preview.sha256 };
  const digest = await requestHash(scope, value); current(check);
  const pending = pendingDerivative(scope);
  if (pending && pending.digest !== digest) throw new Error("REPORT_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest, ...value };
  sessionStorage.setItem(storageKey(scope), JSON.stringify(marker));
  return submit(token, scope, marker, check);
}
export async function resendDerivative(token: string, scope: ReportScope, check: CurrentRequest) {
  const marker = pendingDerivative(scope); if (!marker) throw new Error("REPORT_PENDING_REQUIRED");
  if (marker.digest !== await requestHash(scope, marker)) throw new Error("REPORT_PENDING_INTEGRITY_INVALID");
  return submit(token, scope, marker, check);
}
