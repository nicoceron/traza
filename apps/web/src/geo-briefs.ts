import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { geoSelectionSchema, type GeoSelection } from "./geo-analytics";
import { privateCaseRequest } from "./private-cases";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

const digest = z.string().regex(/^[a-f0-9]{64}$/), text = z.string();
const selector = z.strictObject({ label: text.min(1).max(120), layer_id: text, revision_id: text, circle: z.strictObject({ lon: text, lat: text, radius_m: text }).nullable(), filters: z.record(text, z.array(text)), related_revisions: z.record(text, text) });
export const cityBriefRequestSchema = z.strictObject({ kind: z.literal("city"), title: text.min(1).max(200), question: text.min(1).max(1000), selections: z.array(selector).min(1).max(2) });
const snapshot = z.strictObject({ selector, manifest_json: text.max(65_536), selection_json: text.max(262_144), selection_sha256: digest, related_manifest_json: z.array(text.max(65_536)).max(4) });
export const cityBriefSchema = z.strictObject({ schema_version: z.literal("city-brief/1"), tenant_id: text, principal_id: text, request: cityBriefRequestSchema, snapshots: z.array(snapshot).min(1).max(2), comparison: z.array(z.strictObject({ name: text, label: text, unit: text.nullable(), left: text.nullable(), right: text.nullable(), difference: text.nullable(), status: z.enum(["comparable", "missing_value", "unit_unavailable"]) })).max(100), limitations: z.array(text), sha256: digest });
export type CityBrief = z.infer<typeof cityBriefSchema>;
export type CityBriefRequest = z.infer<typeof cityBriefRequestSchema>;
export type CityBriefSelector = z.infer<typeof selector>;
export type CityBriefReviewState = { preview: { key: string; brief: CityBrief } | null; savedCase: string };
export function cityBriefReview(state: CityBriefReviewState, event: { type: "verify" } | { type: "preview"; key: string; brief: CityBrief } | { type: "saved"; caseId: string }): CityBriefReviewState {
  if (event.type === "verify") return { preview: null, savedCase: "" };
  if (event.type === "preview") return { preview: { key: event.key, brief: event.brief }, savedCase: "" };
  return { preview: null, savedCase: event.caseId };
}
const manifestView = z.object({ layer_id: text, revision_id: text, sha256: digest, city: z.object({ name: text }), source: z.object({ publisher: text, title: text, content_period: text }), acquisition: z.object({ retrieved_to: text }), method_notes: z.array(text) });
export function briefRecords(item: CityBrief["snapshots"][number]) {
  return { manifest: manifestView.parse(JSON.parse(item.manifest_json)), selection: geoSelectionSchema.parse(JSON.parse(item.selection_json)) };
}
export function cityBriefSelector(data: GeoSelection, label: string): CityBriefSelector {
  return { label, layer_id: data.layer_id, revision_id: data.revision_id, circle: data.circle ? { lon: String(data.circle.lon), lat: String(data.circle.lat), radius_m: String(data.circle.radius_m) } : null, filters: Object.fromEntries(Object.entries(data.filters).map(([k, values]) => [k, values.map(String)])), related_revisions: data.related_revisions };
}
async function bytesHash(value: string) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))), byte => byte.toString(16).padStart(2, "0")).join("");
}
function active(current: () => boolean) { if (!current()) throw new Error("WORK_SCOPE_CHANGED"); }
export async function validateCityBrief(value: unknown, scope: WorkActor, expected?: CityBriefRequest) {
  const parsed = cityBriefSchema.parse(value), { sha256, ...body } = parsed;
  if (new TextEncoder().encode(JSON.stringify(parsed)).length > 786_432 || parsed.tenant_id !== scope.tenant || parsed.principal_id !== scope.actor || await canonicalHash(body) !== sha256 || expected && await canonicalHash(parsed.request) !== await canonicalHash(expected)) throw new Error("GEO_BRIEF_INTEGRITY_INVALID");
  if (await canonicalHash(parsed.snapshots.map(item => item.selector)) !== await canonicalHash(parsed.request.selections)) throw new Error("GEO_BRIEF_BINDING_INVALID");
  for (const item of parsed.snapshots) {
    const { manifest, selection } = briefRecords(item);
    if (manifest.layer_id !== item.selector.layer_id || manifest.revision_id !== item.selector.revision_id || selection.layer_id !== item.selector.layer_id || selection.revision_id !== item.selector.revision_id || await bytesHash(item.selection_json) !== item.selection_sha256 || await canonicalHash(selection.related_revisions) !== await canonicalHash(item.selector.related_revisions) || await canonicalHash(selection.filters) !== await canonicalHash(item.selector.filters)) throw new Error("GEO_BRIEF_BINDING_INVALID");
    const circle = item.selector.circle;
    if (circle ? !selection.circle || selection.circle.lon !== Number(circle.lon) || selection.circle.lat !== Number(circle.lat) || selection.circle.radius_m !== Number(circle.radius_m) : selection.circle !== null) throw new Error("GEO_BRIEF_BINDING_INVALID");
    const related = item.related_manifest_json.map(value => manifestView.parse(JSON.parse(value)));
    if (new Set(related.map(m => m.layer_id)).size !== related.length || await canonicalHash(Object.fromEntries(related.map(m => [m.layer_id, m.revision_id]))) !== await canonicalHash(item.selector.related_revisions)) throw new Error("GEO_BRIEF_BINDING_INVALID");
  }
  return parsed;
}
export async function previewCityBrief(token: string, scope: WorkActor, body: CityBriefRequest, current: () => boolean) {
  active(current);
  const result = await validateCityBrief(await privateCaseRequest(token, "/v1/geo-briefs/preview", body, crypto.randomUUID()), scope, body);
  active(current); return result;
}
export async function saveCityBrief(token: string, scope: WorkActor, preview: CityBrief, current: () => boolean) {
  active(current); await validateCityBrief(preview, scope); active(current);
  const records = preview.snapshots.map(briefRecords), content = initialContent(scope.actor);
  content.scope.question = preview.request.question;
  content.scope.geography = [...new Set(records.map(r => r.manifest.city.name))].join(" · ");
  content.scope.as_of = records.map(r => r.manifest.acquisition.retrieved_to.slice(0, 10)).sort().at(-1)!;
  return mutateWork(token, scope, "create", "/v1/geo-briefs", { kind: "market", title: preview.request.title, content, city_brief: preview.request, preview_sha256: preview.sha256, opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "" }, current);
}
