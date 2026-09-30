import { z } from "zod";
import { privateCaseRequest } from "./private-cases";

const id = z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/);
const principal = z.string().max(160).regex(/^(?:[A-Za-z0-9][A-Za-z0-9._:-]*)?$/);
const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/).or(z.literal(""));
export const dispositions = ["pending", "needs_information", "conditionally_approved", "approved", "declined", "expired"] as const;
export const libraryFiltersSchema = z.strictObject({ query: z.string().max(120), kind: z.enum(["", "opportunity", "shortlist", "relationship", "market", "case"]), owner: principal, assignee: principal, reviewer: principal, review: z.enum(["", "unreviewed", "escalated", "needs_information", "complete"]), disposition: z.enum(["", ...dispositions]), freshness: z.enum(["all", "missing", "stale", "current"]), updated_from: day, updated_to: day }).superRefine((value, context) => {
  if (value.updated_from && value.updated_to && value.updated_from > value.updated_to) context.addIssue({ code: "custom", message: "LIBRARY_RANGE_INVALID" });
  if (value.kind === "case" && (value.owner || value.assignee || value.reviewer || value.review || value.disposition)) context.addIssue({ code: "custom", message: "LIBRARY_WORK_FILTER_NOT_APPLICABLE" });
});
export type LibraryFilters = z.infer<typeof libraryFiltersSchema>;
export const defaultLibraryFilters: LibraryFilters = { query: "", kind: "", owner: "", assignee: "", reviewer: "", review: "", disposition: "", freshness: "all", updated_from: "", updated_to: "" };
export const libraryItemSchema = z.strictObject({ case_id: id, title: z.string().min(1).max(300), kind: z.enum(["opportunity", "shortlist", "relationship", "market", "case"]), status: z.string().max(80), revision: z.number().int().positive().nullable(), work_sha256: z.string().regex(/^[a-f0-9]{64}$/).nullable(), owner: id.nullable(), disposition: z.enum(dispositions).nullable(), decided_by: id.nullable(), subjects: z.array(z.string().max(500)).max(5), subject_count: z.number().int().nonnegative(), missing_required: z.number().int().nonnegative(), stale_required: z.number().int().nonnegative(), unreviewed_checks: z.number().int().nonnegative(), candidate_findings: z.number().int().nonnegative(), open_tasks: z.number().int().nonnegative(), assigned_to_me: z.boolean(), has_opportunity_evidence: z.boolean(), updated_at: z.string().datetime({ offset: true }) }).superRefine((value, context) => {
  // A plain case carries no workflow state; workflow rows always bind a revision hash.
  if ((value.kind === "case") !== (value.revision === null) || (value.revision === null) !== (value.work_sha256 === null)) context.addIssue({ code: "custom", message: "LIBRARY_ITEM_STATE_INVALID" });
});
export const libraryPageSchema = z.strictObject({ items: z.array(libraryItemSchema).max(50), next_cursor: z.string().nullable(), as_of: z.string().datetime({ offset: true }), projection_watermark: z.number().int().nonnegative(), order: z.literal("updated_desc_case_id/1") });
export type LibraryItem = z.infer<typeof libraryItemSchema>;
export type LibraryPage = z.infer<typeof libraryPageSchema>;

export function libraryQuery(filters: LibraryFilters, cursor: string | null, limit = 20) {
  const valid = libraryFiltersSchema.parse(filters);
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(valid)) if (value !== "" && !(key === "freshness" && value === "all")) query.set(key, value);
  query.set("limit", String(limit));
  if (cursor) query.set("cursor", cursor);
  return query;
}
/** Server-filtered complete library; the cursor is bound to the applied filters and snapshot. */
export async function readLibrary(token: string, filters: LibraryFilters, cursor: string | null = null, limit = 20, signal?: AbortSignal): Promise<LibraryPage> {
  const page = libraryPageSchema.parse(await privateCaseRequest(token, `/v1/case-library?${libraryQuery(filters, cursor, limit)}`, undefined, undefined, signal));
  const seen = new Set<string>();
  for (const item of page.items) { if (seen.has(item.case_id)) throw new Error("LIBRARY_DUPLICATE_ITEM"); seen.add(item.case_id); }
  return page;
}
export function caseLink(item: { kind: LibraryItem["kind"]; case_id: string }) {
  return { to: item.kind === "opportunity" ? "/cases/$caseId/opportunity" as const : item.kind === "shortlist" ? "/cases/$caseId/shortlist" as const : "/cases/$caseId" as const, params: { caseId: item.case_id } };
}
