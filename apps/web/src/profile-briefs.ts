import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

// Mirrors the closed P01 registry (checked against it by the client tests). The
// browser verifies bindings and exact arithmetic; the server owns every status.
export const profileProjections = {
  "profile-dane-department-gdp-v2": { scope: "department", period: "period", dimension: null, context: false },
  "profile-dane-department-gdp-activity-v1": { scope: "department", period: "period", dimension: "activity_code", context: false },
  "profile-dane-department-population-v2": { scope: "department", period: "period", dimension: null, context: false },
  "profile-dane-department-cenu-v2": { scope: "department", period: "period", dimension: null, context: false },
  "profile-dane-department-poverty-v1": { scope: "department", period: "period", dimension: null, context: false },
  "profile-dane-department-capital-ipc-v1": { scope: "department", period: "period", dimension: null, context: true },
  "profile-dane-municipality-value-added-v1": { scope: "municipality", period: "period", dimension: null, context: false },
  "profile-dane-municipality-ipc-v1": { scope: "municipality", period: "period", dimension: null, context: false },
  "profile-dane-national-geih-comparator-v2": { scope: "national", period: "period", dimension: null, context: true },
  "profile-dane-national-ipc-series-v1": { scope: "national", period: "period", dimension: null, context: true },
  "profile-dane-national-ipc-snapshot-v1": { scope: "national", period: "period", dimension: null, context: true },
  "profile-dane-national-ipc-divisions-v1": { scope: "national", period: "period", dimension: "division", context: true },
  "profile-dane-national-sipsa-pulse-v2": { scope: "national", period: "latest_period", dimension: "product", context: true },
} as const;
export type ProjectionId = keyof typeof profileProjections;
const projectionIds = Object.keys(profileProjections) as [ProjectionId, ...ProjectionId[]];
export const CAPITAL_IPC: ProjectionId = "profile-dane-department-capital-ipc-v1";
export const profileArtifactSha256 = "0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e";
export const profileLimitations = [
  "Se conserva la proyección agregada exacta, no los archivos originales del DANE. Sus URL, revisiones y hashes son procedencia registrada; no se verificó la fuente actual.",
  "Cada medida conserva su territorio, periodo, unidad y universo. Los datos ausentes no son cero ni se sustituyen con otro año, ciudad o promedio nacional.",
  "El contexto nacional y el IPC de capitales se muestran aparte; no son estimaciones locales. SIPSA describe mercados coincidentes, no un índice nacional ni precios territoriales.",
  "La comparación descriptiva usa A menos B solo con dimensiones compatibles. No estima demanda, causalidad, significancia estadística ni conveniencia de inversión.",
  "No se suman tasas, participaciones ni componentes de volumen encadenado. Los importes corrientes no miden crecimiento real y la GEIH conserva posibles rupturas metodológicas.",
  "Completa significa completa para la selección declarada, no para todos los datos del DANE. El corte de periodos no demuestra qué información se conocía en esa fecha.",
];
export const profileStatusLabels = {
  comparable: "Comparación descriptiva compatible",
  single_selection: "Una sola selección",
  separate_context: "Contexto separado; sin diferencia territorial",
  not_comparable: "Sin par de valores disponibles; no comparable",
  different_parent_denominator: "Departamentos de referencia distintos; no se resta",
  different_basis: "Base de denominador o producto distinta; no se resta",
} as const;
export const profileStateLabels = {
  observed: "Observación publicada",
  no_selected_period: "Sin observación para este periodo o dimensión",
  not_published_for_scope: "No publicado para este territorio",
  ambiguous_key: "Clave duplicada; no se elige un valor",
} as const;

const text = z.string().min(1);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const period = z.string().regex(/^[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?$/);
const dimension = z.string().min(1).max(300);
const geographyId = z.string().regex(/^geo-divipola-[0-9]{2}(?:[0-9]{3})?$/);
const projection = z.enum(projectionIds);
const geographySchema = z.strictObject({
  geography_id: geographyId, scheme: z.literal("DIVIPOLA"), code: text, name: text,
  level: z.enum(["department", "municipality"]), parent_geography_id: text.nullable(),
  valid_from: text.nullable(), valid_to: text.nullable(),
  geography_version_id: z.literal("divipola-observed-2024-12-30"),
});
const measureSchema = z.strictObject({ field: text.max(80), label: text.max(1000), unit: text.max(1000), difference_unit: text.max(1000), nullable: z.boolean() });
export const profileGroupSchema = z.strictObject({
  projection_id: projection, label: text.max(1000), serving_scope: z.enum(["department", "municipality", "national"]),
  statistical_scope: text.max(1000), definition_sha256: digest, meaning_sha256: digest, supplement_sha256: digest,
  measures: z.array(measureSchema).min(1).max(10), periods: z.array(period).max(400),
  dimensions: z.array(z.strictObject({ value: dimension, label: text.max(1000) })).max(32),
  observations: z.array(z.tuple([period, dimension.nullable()])).max(2000),
});
export const profileCatalogSchema = z.strictObject({
  schema_version: z.literal("dane-profile-catalog/1"),
  provider_version: z.literal("dane-decision-backbone-2026-09-04-v2"),
  artifact_sha256: z.literal(profileArtifactSha256),
  geography: geographySchema, geography_version_json: text.max(8192), as_of: text.nullable(),
  groups: z.array(profileGroupSchema).min(7).max(11), limitations: z.array(text), sha256: digest,
});
const selectionSchema = z.strictObject({ label: text.max(120), geography_id: geographyId, as_of: text.nullable(), catalog_sha256: digest });
export const profileGroupSelectionSchema = z.strictObject({
  projection_id: projection, fields: z.array(text.max(80)).min(1).max(10),
  periods: z.array(period).min(1).max(400), dimensions: z.array(dimension).max(32),
});
export const profileRequestSchema = z.strictObject({
  title: text.max(200), question: text.max(1000),
  selections: z.array(selectionSchema).min(1).max(2), groups: z.array(profileGroupSelectionSchema).min(1).max(11),
});
const groupSnapshotSchema = z.strictObject({
  projection_id: projection, definition_json: text.max(16384), meaning_json: text.max(16384),
  supplement_json: text.max(16384), rows_json: z.array(text.max(4096)).max(2000), rows_sha256: digest,
});
const state = z.enum(["observed", "no_selected_period", "not_published_for_scope", "ambiguous_key"]);
const status = z.enum(["comparable", "single_selection", "separate_context", "not_comparable", "different_parent_denominator", "different_basis"]);
export const profileBriefSchema = z.strictObject({
  schema_version: z.literal("dane-profile-brief/1"), tenant_id: text.max(160), principal_id: text.max(160),
  request: profileRequestSchema,
  snapshots: z.array(z.strictObject({ selector: selectionSchema, catalog: profileCatalogSchema, groups: z.array(groupSnapshotSchema).max(11) })).min(1).max(2),
  national_context: z.array(groupSnapshotSchema).max(5),
  rows: z.array(z.strictObject({
    projection_id: projection, period, dimension: dimension.nullable(), left_state: state, right_state: state.nullable(),
    values: z.array(z.strictObject({ field: text.max(80), left: text.nullable(), right: text.nullable(), difference: text.nullable(), status })).min(1).max(10),
  })).max(4000),
  limitations: z.array(text), sha256: digest,
});
export type ProfileCatalog = z.infer<typeof profileCatalogSchema>;
export type ProfileGroup = z.infer<typeof profileGroupSchema>;
export type ProfileGroupSelection = z.infer<typeof profileGroupSelectionSchema>;
export type ProfileRequest = z.infer<typeof profileRequestSchema>;
export type ProfileBrief = z.infer<typeof profileBriefSchema>;
export type ProfileGroupSnapshot = z.infer<typeof groupSnapshotSchema>;
type Key = [string, string | null];

function active(current: () => boolean) {
  if (!current()) throw new Error("PROFILE_SCOPE_CHANGED");
}
function check(valid: unknown, code = "PROFILE_BRIEF_BINDING_INVALID"): asserts valid {
  if (!valid) throw new Error(code);
}
async function textHash(value: string) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))), byte => byte.toString(16).padStart(2, "0")).join("");
}
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);
const sorted = (values: string[]) => same(values, [...new Set(values)].sort());
const keyOrder = (left: Key, right: Key) => left[0] < right[0] ? -1 : left[0] > right[0] ? 1 : (left[1] ?? "") < (right[1] ?? "") ? -1 : (left[1] ?? "") > (right[1] ?? "") ? 1 : 0;
export function expectedProjections(level: "department" | "municipality") {
  return projectionIds.filter(id => [level, "national"].includes(profileProjections[id].scope));
}
export function geographyLevel(id: string) {
  return id.length === "geo-divipola-00".length ? "department" : "municipality";
}

/** Exact decimal tokens; differences are checked before any display rounding. */
function decimal(value: string): [bigint, number] {
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!match) throw new Error("PROFILE_VALUE_INVALID");
  const fraction = match[3] ?? "", exponent = Number(match[4] ?? "0");
  if (Math.abs(exponent) > 60 || fraction.length > 60) throw new Error("PROFILE_VALUE_INVALID");
  return [BigInt(`${match[1]}${match[2]}${fraction}`), fraction.length - exponent];
}
function scaled(values: string[]) {
  const parsed = values.map(decimal), scale = Math.max(...parsed.map(item => item[1]));
  return parsed.map(([digits, places]) => digits * 10n ** BigInt(scale - places));
}
function sameNumber(raw: unknown, shown: string | null) {
  if (raw === undefined || raw === null) return shown === null;
  if (shown === null || typeof raw !== "number" || !Number.isFinite(raw)) return false;
  const [left, right] = scaled([String(raw), shown]);
  return left === right;
}
function exactDifference(left: string, right: string, difference: string) {
  const [a, b, d] = scaled([left, right, difference]);
  return a! - b! === d;
}

export function rowKey(id: ProjectionId, row: Record<string, unknown>): Key {
  const spec = profileProjections[id];
  return [String(row[spec.period]), spec.dimension ? String(row[spec.dimension]) : null];
}
export function profileRows(group: ProfileGroupSnapshot) {
  return group.rows_json.map(raw => JSON.parse(raw) as Record<string, unknown>);
}

export async function validateProfileCatalog(value: unknown, geographyId: string, asOf: string | null) {
  const catalog = profileCatalogSchema.parse(value), { sha256, ...body } = catalog;
  check(await canonicalHash(body) === sha256 && catalog.geography.geography_id === geographyId
    && catalog.geography.level === geographyLevel(geographyId) && catalog.as_of === asOf
    && same(catalog.limitations, profileLimitations)
    && same(catalog.groups.map(group => group.projection_id), expectedProjections(catalog.geography.level))
    && JSON.parse(catalog.geography_version_json).geography_version_id === catalog.geography.geography_version_id, "PROFILE_CATALOG_BINDING_INVALID");
  for (const group of catalog.groups) {
    const values = group.dimensions.map(item => item.value), hasDimension = profileProjections[group.projection_id].dimension !== null;
    check(group.serving_scope === profileProjections[group.projection_id].scope && sorted(group.periods) && sorted(values)
      && (hasDimension ? values.length > 0 || !group.periods.length : !values.length) && same(group.observations, [...group.observations].sort(keyOrder))
      && group.observations.every(([item, key]) => group.periods.includes(item) && (key === null ? !hasDimension : values.includes(key))), "PROFILE_CATALOG_BINDING_INVALID");
  }
  return catalog;
}

export async function readProfileCatalog(token: string, geographyId: string, current: () => boolean) {
  active(current);
  const response = await privateCaseRequest(token, `/v1/profile-briefs/catalog?${new URLSearchParams({ geography_id: geographyId })}`);
  active(current);
  const catalog = await validateProfileCatalog(response, geographyId, null);
  active(current);
  return catalog;
}

export async function validateProfileBrief(value: unknown, scope: Pick<WorkActor, "tenant"> & Partial<WorkActor>, expected?: ProfileRequest) {
  const brief = profileBriefSchema.parse(value), { sha256, ...body } = brief;
  check(new TextEncoder().encode(JSON.stringify(brief)).length <= 786_432 && brief.tenant_id === scope.tenant
    && (!scope.actor || brief.principal_id === scope.actor) && await canonicalHash(body) === sha256
    && (!expected || await canonicalHash(brief.request) === await canonicalHash(expected))
    && await canonicalHash(brief.snapshots.map(item => item.selector)) === await canonicalHash(brief.request.selections)
    && same(brief.limitations, profileLimitations));
  const national = brief.request.groups.filter(item => profileProjections[item.projection_id].scope === "national").map(item => item.projection_id);
  const local = brief.request.groups.filter(item => profileProjections[item.projection_id].scope !== "national").map(item => item.projection_id);
  check(same(brief.national_context.map(item => item.projection_id), national));
  const first = brief.snapshots[0]!.catalog;
  for (const snapshot of brief.snapshots) {
    const catalog = await validateProfileCatalog(snapshot.catalog, snapshot.selector.geography_id, snapshot.selector.as_of);
    check(catalog.sha256 === snapshot.selector.catalog_sha256 && catalog.geography.level === first.geography.level
      && catalog.as_of === first.as_of && same(snapshot.groups.map(item => item.projection_id), local));
  }
  let position = 0, occurrences = 0;
  for (const selected of brief.request.groups) {
    const id = selected.projection_id, spec = profileProjections[id];
    const sides = spec.scope === "national" ? [{ catalog: first, group: brief.national_context.find(item => item.projection_id === id)! }]
      : brief.snapshots.map(item => ({ catalog: item.catalog, group: item.groups.find(group => group.projection_id === id)! }));
    const indexes: Array<{ published: boolean; rows: Map<string, Record<string, unknown>[]> }> = [];
    for (const { catalog, group } of sides) {
      const metadata = catalog.groups.find(item => item.projection_id === id)!;
      check(await textHash(group.definition_json) === metadata.definition_sha256 && await textHash(group.meaning_json) === metadata.meaning_sha256
        && await textHash(group.supplement_json) === metadata.supplement_sha256 && await canonicalHash(group.rows_json) === group.rows_sha256
        && selected.fields.every(field => metadata.measures.some(measure => measure.field === field))
        && selected.periods.every(item => metadata.periods.includes(item))
        && selected.dimensions.every(item => metadata.dimensions.some(entry => entry.value === item)));
      // Exactly the reviewed observations inside the declared selection: none extra, none missing.
      const rows = profileRows(group), index = new Map<string, Record<string, unknown>[]>();
      const wanted = metadata.observations.filter(([item, key]) => selected.periods.includes(item) && (key === null || selected.dimensions.includes(key)));
      check(same(rows.map(row => rowKey(id, row)).sort(keyOrder), wanted), "PROFILE_ROWS_INVALID");
      for (const row of rows) index.set(JSON.stringify(rowKey(id, row)), [...(index.get(JSON.stringify(rowKey(id, row))) ?? []), row]);
      indexes.push({ published: metadata.observations.length > 0, rows: index });
      occurrences += rows.length * (spec.scope === "national" ? brief.snapshots.length : 1);
    }
    for (const item of selected.periods) for (const key of selected.dimensions.length ? selected.dimensions : [null]) {
      const row = brief.rows[position++];
      check(row && row.projection_id === id && row.period === item && row.dimension === key
        && same(row.values.map(entry => entry.field), selected.fields) && (row.right_state === null) === (sides.length === 1), "PROFILE_ROWS_INVALID");
      const observed = indexes.map(({ published, rows }) => {
        const matches = rows.get(JSON.stringify([item, key])) ?? [];
        const value = !published ? "not_published_for_scope" : !matches.length ? "no_selected_period" : matches.length > 1 ? "ambiguous_key" : "observed";
        return { state: value, row: value === "observed" ? matches[0]! : null };
      });
      check(row.left_state === observed[0]!.state && (sides.length === 1 || row.right_state === observed[1]!.state));
      for (const entry of row.values) {
        check(sameNumber(observed[0]!.row?.[entry.field], entry.left) && sameNumber(observed[1]?.row?.[entry.field], entry.right)
          && (entry.status === "comparable" ? entry.left !== null && entry.right !== null && entry.difference !== null && exactDifference(entry.left, entry.right, entry.difference) : entry.difference === null)
          && (spec.context ? entry.status === "separate_context" : sides.length === 1 ? entry.status === "single_selection" : !["single_selection", "separate_context"].includes(entry.status)));
      }
    }
  }
  check(occurrences <= 2000 && position === brief.rows.length, "PROFILE_ROWS_INVALID");
  return brief;
}

export function profileScopeLabel(brief: ProfileBrief) {
  return brief.snapshots.map(item => `${item.catalog.geography.name} (${item.catalog.geography.code})`).join(" · ");
}

export async function previewProfileBrief(token: string, scope: WorkActor, request: ProfileRequest, current: () => boolean) {
  active(current);
  const body = profileRequestSchema.parse(request);
  const response = await privateCaseRequest(token, "/v1/profile-briefs/preview", body, crypto.randomUUID());
  active(current);
  const brief = await validateProfileBrief(response, scope, body);
  active(current);
  return brief;
}

export async function saveProfileBrief(token: string, scope: WorkActor, value: ProfileBrief, current: () => boolean) {
  active(current);
  const brief = await validateProfileBrief(value, scope);
  active(current);
  const content = initialContent(scope.actor);
  content.scope.question = brief.request.question;
  content.scope.geography = profileScopeLabel(brief);
  return mutateWork(token, scope, "create", "/v1/profile-briefs", {
    kind: "market", title: brief.request.title, content, profile_brief: brief.request,
    preview_sha256: brief.sha256, opportunity_case_id: null, candidate_ids: [], market_query: "", market_family: "",
  }, current);
}
