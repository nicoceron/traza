import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { privateCaseRequest } from "./private-cases";
import { initialContent, mutateWork, type WorkActor } from "./workflows";

const text = z.string().min(1);
const digest = text.regex(/^[a-f0-9]{64}$/);
const period = text.regex(/^[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?$/);
const projection = text.regex(/^profile-dane-[a-z0-9-]+-v[12]$/);
const geographySchema = z.strictObject({
  geography_id: text.regex(/^geo-divipola-[0-9]{2}(?:[0-9]{3})?$/),
  scheme: z.literal("DIVIPOLA"), code: text, name: text,
  level: z.enum(["department", "municipality"]),
  parent_geography_id: text.nullable(), valid_from: text.nullable(), valid_to: text.nullable(),
  geography_version_id: z.literal("divipola-observed-2024-12-30"),
});
const measureSchema = z.strictObject({
  field: text, label: text, unit: text, difference_unit: text, nullable: z.boolean(),
});
export const profileGroupSchema = z.strictObject({
  projection_id: projection, label: text,
  serving_scope: z.enum(["department", "municipality", "national"]), statistical_scope: text,
  definition_sha256: digest, meaning_sha256: digest, supplement_sha256: digest,
  measures: z.array(measureSchema).min(1).max(10), periods: z.array(period).max(400),
  dimensions: z.array(z.strictObject({ value: text.max(1000), label: text.max(1000) })).max(32),
  available_rows: z.number().int().min(0).max(2000),
  row_identities: z.array(z.strictObject({ period, dimension: text.nullable(), sha256: digest })).max(2000),
});
export const profileCatalogSchema = z.strictObject({
  schema_version: z.literal("dane-profile-catalog/1"),
  provider_version: z.literal("dane-decision-backbone-2026-09-04-v2"),
  artifact_sha256: z.literal("0586cd8f183240cd78d83574ce2e80a4ca88fd820cbf1f89310695d8d7faf23e"),
  geography: geographySchema, geography_version_json: text.max(65536), as_of: text.nullable(),
  groups: z.array(profileGroupSchema).min(1).max(13), limitations: z.array(text), sha256: digest,
});
const selectorSchema = z.strictObject({
  label: text.max(120), geography_id: geographySchema.shape.geography_id,
  as_of: text.nullable(), catalog_sha256: digest,
});
export const profileGroupSelectionSchema = z.strictObject({
  projection_id: projection, fields: z.array(text).min(1).max(10),
  periods: z.array(period).min(1).max(400), dimensions: z.array(text.max(1000)).max(32),
});
export const profileRequestSchema = z.strictObject({
  title: text.max(200), question: text.max(1000),
  selections: z.array(selectorSchema).min(1).max(2),
  groups: z.array(profileGroupSelectionSchema).min(1).max(13),
});
const snapshotGroupSchema = z.strictObject({
  projection_id: projection, definition_json: text.max(16384), meaning_json: text.max(32768),
  rows_json: z.array(text.max(16384)).max(2000), rows_sha256: digest,
  supplement_json: text.max(8192),
});
export const profileBriefSchema = z.strictObject({
  schema_version: z.literal("dane-profile-brief/1"), tenant_id: text, principal_id: text,
  request: profileRequestSchema,
  snapshots: z.array(z.strictObject({
    selector: selectorSchema, catalog: profileCatalogSchema, groups: z.array(snapshotGroupSchema).max(13),
  })).min(1).max(2),
  national_context: z.array(snapshotGroupSchema).max(5),
  rows: z.array(z.strictObject({
    projection_id: projection, period, dimension: text.nullable(),
    values: z.array(z.strictObject({
      field: text, left: text.nullable(), right: text.nullable(), difference: text.nullable(),
      status: z.enum(["comparable", "single_selection", "separate_context", "missing_or_ambiguous", "different_parent_denominator"]),
    })).min(1).max(10),
  })).max(2000),
  limitations: z.array(text), sha256: digest,
});
export type ProfileCatalog = z.infer<typeof profileCatalogSchema>;
export type ProfileGroup = z.infer<typeof profileGroupSchema>;
export type ProfileGroupSelection = z.infer<typeof profileGroupSelectionSchema>;
export type ProfileRequest = z.infer<typeof profileRequestSchema>;
export type ProfileBrief = z.infer<typeof profileBriefSchema>;

export const profileStatusLabels: Record<ProfileBrief["rows"][number]["values"][number]["status"], string> = {
  comparable: "Comparación descriptiva compatible",
  single_selection: "Una selección",
  separate_context: "Contexto separado; sin diferencia territorial",
  missing_or_ambiguous: "Dato ausente o clave ambigua; no comparable",
  different_parent_denominator: "Departamentos de referencia distintos; no comparable",
};
function active(current: () => boolean) {
  if (!current()) throw new Error("PROFILE_SCOPE_CHANGED");
}
function requireValid(valid: unknown) {
  if (!valid) throw new Error("PROFILE_BRIEF_BINDING_INVALID");
}
async function textHash(value: string) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value))))
    .map(byte => byte.toString(16).padStart(2, "0")).join("");
}
function unique(values: string[]) { return new Set(values).size === values.length; }
function sameValues(a: string[], b: string[]) { return JSON.stringify(a) === JSON.stringify(b); }

export async function validateProfileCatalog(value: unknown, geographyId: string, asOf: string | null) {
  const catalog = profileCatalogSchema.parse(value);
  const { sha256, ...body } = catalog;
  requireValid(await canonicalHash(body) === sha256 && catalog.geography.geography_id === geographyId
    && catalog.as_of === asOf && unique(catalog.groups.map(group => group.projection_id)));
  const reference = JSON.parse(catalog.geography_version_json);
  requireValid(reference.geography_version_id === catalog.geography.geography_version_id);
  for (const group of catalog.groups) {
    requireValid([catalog.geography.level, "national"].includes(group.serving_scope)
      && unique(group.measures.map(item => item.field)) && unique(group.periods)
      && unique(group.dimensions.map(item => item.value))
      && group.available_rows === group.row_identities.length
      && group.row_identities.every(row => group.periods.includes(row.period)
        && (row.dimension === null ? !group.dimensions.length : group.dimensions.some(item => item.value === row.dimension))));
  }
  return catalog;
}

export async function readProfileCatalog(token: string, geographyId: string, current: () => boolean) {
  active(current);
  const query = new URLSearchParams({ geography_id: geographyId });
  const response = await privateCaseRequest(token, `/v1/profile-briefs/catalog?${query}`);
  active(current);
  const result = await validateProfileCatalog(response, geographyId, null);
  active(current);
  return result;
}

/** Exact decimal comparison only; the server owns the reviewed statistical rules. */
function decimal(value: string): [bigint, number] {
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(value);
  if (!match) throw new Error("PROFILE_VALUE_INVALID");
  const fraction = match[3] ?? "", exponent = Number(match[4] ?? "0");
  if (Math.abs(exponent) > 100 || fraction.length > 100) throw new Error("PROFILE_VALUE_INVALID");
  return [BigInt((match[1] ?? "") + match[2] + fraction), fraction.length - exponent];
}
function exactDifference(a: string, b: string, difference: string) {
  const values = [decimal(a), decimal(b), decimal(difference)];
  const scale = Math.max(...values.map(item => item[1]));
  const integers = values.map(([value, places]) => value * 10n ** BigInt(scale - places));
  return integers[0]! - integers[1]! === integers[2];
}
function sameNumber(a: unknown, b: string | null) {
  return a === null || a === undefined ? b === null
    : typeof a === "number" && Number.isFinite(a) && b !== null && exactDifference(String(a), b, "0");
}

export async function validateProfileBrief(value: unknown, scope: Pick<WorkActor, "tenant"> & Partial<WorkActor>, expected?: ProfileRequest) {
  const brief = profileBriefSchema.parse(value), { sha256, ...body } = brief;
  requireValid(new TextEncoder().encode(JSON.stringify(brief)).length <= 786432
    && brief.tenant_id === scope.tenant && (!scope.actor || brief.principal_id === scope.actor)
    && await canonicalHash(body) === sha256
    && (!expected || await canonicalHash(brief.request) === await canonicalHash(expected))
    && await canonicalHash(brief.snapshots.map(item => item.selector)) === await canonicalHash(brief.request.selections)
    && unique(brief.request.groups.map(item => item.projection_id)));
  const first = brief.snapshots[0]!;
  for (const snapshot of brief.snapshots) {
    const catalog = await validateProfileCatalog(snapshot.catalog, snapshot.selector.geography_id, snapshot.selector.as_of);
    requireValid(catalog.sha256 === snapshot.selector.catalog_sha256
      && catalog.geography.level === first.catalog.geography.level
      && catalog.geography.geography_version_id === first.catalog.geography.geography_version_id
      && catalog.as_of === first.catalog.as_of
      && new TextEncoder().encode(JSON.stringify(snapshot)).length <= 393216);
    const locals = brief.request.groups.filter(selected => catalog.groups.find(group => group.projection_id === selected.projection_id)?.serving_scope !== "national");
    requireValid(sameValues(snapshot.groups.map(group => group.projection_id), locals.map(group => group.projection_id)));
  }
  const nationals = brief.request.groups.filter(selected => first.catalog.groups.find(group => group.projection_id === selected.projection_id)?.serving_scope === "national");
  requireValid(sameValues(brief.national_context.map(group => group.projection_id), nationals.map(group => group.projection_id)));
  let rowCount = 0;
  const expectedRowKeys: string[] = [];
  for (const selected of brief.request.groups) {
    requireValid(unique(selected.fields) && unique(selected.periods) && unique(selected.dimensions));
    const sourceRows: Array<Map<string, Record<string, unknown> | null>> = [];
    for (const snapshot of brief.snapshots) {
      const metadata = snapshot.catalog.groups.find(group => group.projection_id === selected.projection_id);
      const source = [...snapshot.groups, ...brief.national_context].find(group => group.projection_id === selected.projection_id);
      if (!metadata || !source) throw new Error("PROFILE_GROUP_MISSING");
      requireValid(selected.fields.every(field => metadata.measures.some(measure => measure.field === field))
        && selected.periods.every(item => metadata.periods.includes(item))
        && Boolean(selected.dimensions.length) === Boolean(metadata.dimensions.length)
        && selected.dimensions.every(item => metadata.dimensions.some(dimension => dimension.value === item))
        && await textHash(source.definition_json) === metadata.definition_sha256
        && await textHash(source.meaning_json) === metadata.meaning_sha256
        && await textHash(source.supplement_json) === metadata.supplement_sha256
        && await canonicalHash(source.rows_json) === source.rows_sha256);
      const definition = JSON.parse(source.definition_json);
      const meaning = JSON.parse(source.meaning_json);
      requireValid(definition.metric_version_id === selected.projection_id && definition.scope === metadata.serving_scope
        && meaning.metric_version_id === selected.projection_id && meaning.statistical_scope === metadata.statistical_scope);
      const expectedHashes = metadata.row_identities.filter(row => selected.periods.includes(row.period)
        && (row.dimension === null || selected.dimensions.includes(row.dimension))).map(row => row.sha256).sort();
      const hashes = await Promise.all(source.rows_json.map(textHash));
      requireValid(sameValues(hashes.sort(), expectedHashes));
      const rows = new Map<string, Record<string, unknown> | null>();
      for (const raw of source.rows_json) {
        const row = JSON.parse(raw) as Record<string, unknown>;
        // Match by the catalog's exact raw-row digest, preserving original numeric bytes.
        const digest = await textHash(raw);
        const item = metadata.row_identities.find(entry => entry.sha256 === digest);
        if (!item) throw new Error("PROFILE_ROW_UNKNOWN");
        const key = JSON.stringify([item.period, item.dimension]);
        rows.set(key, rows.has(key) ? null : row);
      }
      rowCount += source.rows_json.length;
      sourceRows.push(rows);
    }
    const metadata = first.catalog.groups.find(group => group.projection_id === selected.projection_id)!;
    const context = metadata.serving_scope === "national" || metadata.statistical_scope !== metadata.serving_scope;
    for (const period of selected.periods) for (const dimension of selected.dimensions.length ? selected.dimensions : [null]) {
      const key = JSON.stringify([selected.projection_id, period, dimension]);
      expectedRowKeys.push(key);
      const row = brief.rows.find(item => JSON.stringify([item.projection_id, item.period, item.dimension]) === key);
      if (!row) throw new Error("PROFILE_ROW_MISSING");
      requireValid(sameValues(row.values.map(item => item.field), selected.fields));
      const a = sourceRows[0]!.get(JSON.stringify([period, dimension]));
      const b = sourceRows[1]?.get(JSON.stringify([period, dimension]));
      for (const value of row.values) {
        const left = a?.[value.field], right = metadata.serving_scope === "national" ? null : b?.[value.field];
        const parentMismatch = value.field === "department_value_added_share_percent" && brief.snapshots.length === 2
          && first.catalog.geography.parent_geography_id !== brief.snapshots[1]!.catalog.geography.parent_geography_id;
        const status = context ? "separate_context" : brief.snapshots.length === 1 ? "single_selection"
          : parentMismatch ? "different_parent_denominator" : left == null || right == null ? "missing_or_ambiguous" : "comparable";
        requireValid(sameNumber(left, value.left) && sameNumber(right, value.right) && value.status === status
          && (status === "comparable" ? value.left !== null && value.right !== null && value.difference !== null
            && exactDifference(value.left, value.right, value.difference) : value.difference === null));
      }
    }
  }
  requireValid(rowCount <= 2000 && sameValues(expectedRowKeys, brief.rows.map(row => JSON.stringify([row.projection_id, row.period, row.dimension])))
    && sameValues(brief.limitations, first.catalog.limitations));
  return brief;
}

export async function previewProfileBrief(token: string, scope: WorkActor, request: ProfileRequest, current: () => boolean) {
  active(current);
  const body = profileRequestSchema.parse(request);
  const result = await privateCaseRequest(token, "/v1/profile-briefs/preview", body, crypto.randomUUID());
  active(current);
  const brief = await validateProfileBrief(result, scope, body);
  active(current);
  return brief;
}
export async function saveProfileBrief(token: string, scope: WorkActor, brief: ProfileBrief, current: () => boolean) {
  active(current);
  await validateProfileBrief(brief, scope);
  active(current);
  const content = initialContent(scope.actor);
  content.scope.question = brief.request.question;
  content.scope.geography = brief.snapshots.map(snapshot => snapshot.catalog.geography.name).join(" · ");
  return mutateWork(token, scope, "create", "/v1/profile-briefs", {
    kind: "market", title: brief.request.title, content, profile_brief: brief.request,
    preview_sha256: brief.sha256, candidate_ids: [], opportunity_case_id: null,
    market_query: "", market_family: "",
  }, current);
}
