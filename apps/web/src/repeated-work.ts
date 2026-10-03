import { z } from "zod";
import { canonicalHash } from "./opportunities";
import { PrivateRequestError, privateCaseRequest, safePrivateOrigin } from "./private-cases";
import { privateRequestFetch } from "./customer-auth";
import { batchFileSchema } from "./batch-intake";
import type { Work } from "./workflows";

const text = z.string();
const time = text;
const positive = z.number().int().positive();
export const portfolioMemberSchema = z.strictObject({
  case_id: text,
  owner: text,
  relationship: text,
  tags: z.array(text),
  next_review: time.nullable(),
});
export const portfolioSchema = z.strictObject({
  portfolio_id: text,
  tenant_id: text,
  version: positive,
  title: text,
  owner: text,
  members: z.array(portfolioMemberSchema).max(100),
  updated_at: time,
});
const batchRowSchema = z.strictObject({ row_id: text, case_id: text });
const batchInputSchema = z.strictObject({
  title: text,
  policy_version: text,
  rows: z.array(batchRowSchema).min(1).max(100),
  import_file: batchFileSchema.optional(),
});
const previewRowSchema = batchRowSchema.extend({
  source_identities: z.array(text),
  case_revision: positive.nullable(),
  error: text.nullable(),
  duplicate_of: text.nullable(),
});
export const previewSchema = z.strictObject({
  input: batchInputSchema,
  rows: z.array(previewRowSchema).max(100),
  preview_sha256: text.regex(/^[a-f0-9]{64}$/),
  executable_items: z.number().int().nonnegative(),
  maximum_source_calls: z.number().int().nonnegative(),
  provider_cost: z.literal("no_paid_provider_authorized"),
  usage_policy: text,
});
export async function readBatchPreview(token: string, input: z.infer<typeof batchInputSchema>) {
  const body = { ...input, title: input.title.trim(), policy_version: input.policy_version.trim() };
  const preview = previewSchema.parse(await privateCaseRequest(token, "/v1/batches/preview", body, crypto.randomUUID()));
  if (await canonicalHash(preview.input) !== await canonicalHash(body) || preview.preview_sha256 !== await canonicalHash({ input: preview.input, rows: preview.rows })) throw new Error("BATCH_PREVIEW_MISMATCH");
  return preview;
}
export const batchSchema = z.strictObject({
  batch_id: text,
  tenant_id: text,
  title: text,
  policy_version: text,
  version: positive,
  state: z.enum(["queued", "running", "completed", "partial", "cancelled"]),
  created_at: time,
  updated_at: time,
  items: z
    .array(
      previewRowSchema.extend({
        state: z.enum([
          "pending",
          "running",
          "succeeded",
          "failed",
          "cancelled",
          "duplicate",
        ]),
        attempts: z.number().int().nonnegative(),
        ever_started: z.boolean(),
        refresh_generation: positive,
        result_revision: positive.nullable(),
        error_code: text.nullable(),
        lease_until: time.nullable(),
      }),
    )
    .max(100),
});
const count = z.number().int().nonnegative();
/** Exact per-row export document (P01 `batch.results/1`): every state stays countable. */
export const batchExportSchema = z.strictObject({
  kind: z.literal("batch.results/1"),
  batch_id: text,
  tenant_id: text,
  title: text,
  policy_version: text,
  version: positive,
  state: batchSchema.shape.state,
  created_at: time,
  updated_at: time,
  exported_at: time,
  item_count: count.max(100),
  state_counts: z.strictObject({ pending: count, running: count, succeeded: count, failed: count, cancelled: count, duplicate: count }),
  items: batchSchema.shape.items,
});
export const batchExportHeaders = ["lote_id", "lote_version", "lote_estado", "lote_titulo", "politica_version", "lote_actualizado", "fila", "caso_id", "caso_revision", "identidades_fuente", "estado", "duplicado_de", "intentos", "iniciada", "generacion_refresco", "revision_resultado", "codigo_error", "error_vista_previa", "en_ejecucion_hasta"] as const;
/** Strict reader for the server's fully quoted CSV; anything else is rejected, not repaired. */
export function parseQuotedCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [], index = 0;
  while (index < text.length) {
    if (text[index] !== '"') throw new Error("BATCH_EXPORT_INTEGRITY_INVALID");
    let cell = "";
    index++;
    for (;;) {
      const quote = text.indexOf('"', index);
      if (quote < 0) throw new Error("BATCH_EXPORT_INTEGRITY_INVALID");
      cell += text.slice(index, quote);
      if (text[quote + 1] === '"') { cell += '"'; index = quote + 2; continue; }
      index = quote + 1;
      break;
    }
    row.push(cell);
    if (text[index] === ",") { index++; continue; }
    if (text.startsWith("\r\n", index)) { rows.push(row); row = []; index += 2; continue; }
    throw new Error("BATCH_EXPORT_INTEGRITY_INVALID");
  }
  if (row.length) throw new Error("BATCH_EXPORT_INTEGRITY_INVALID");
  return rows;
}
export function batchExportFilename(batch: Pick<Batch, "batch_id" | "version">, format: "csv" | "json") {
  return `lote-${batch.batch_id.toLowerCase().replace(/[^a-z0-9-]/g, "-").slice(0, 120)}-v${batch.version}.${format}`;
}
async function digestHex(bytes: ArrayBuffer) {
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), value => value.toString(16).padStart(2, "0")).join("");
}
/** Verify the audited attachment is the exact displayed batch version before saving it. */
export async function verifyBatchExport(batch: Batch, scope: RepeatScope, format: "csv" | "json", bytes: ArrayBuffer, etag: string | null) {
  if (etag !== `"${await digestHex(bytes)}"`) throw new Error("BATCH_EXPORT_INTEGRITY_INVALID");
  const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  const rows = batch.items.map(item => item.row_id);
  if (format === "json") {
    const exported = batchExportSchema.parse(JSON.parse(text));
    const counts = { pending: 0, running: 0, succeeded: 0, failed: 0, cancelled: 0, duplicate: 0 };
    for (const item of exported.items) counts[item.state]++;
    const countsMatch = (Object.keys(counts) as Array<keyof typeof counts>).every(state => counts[state] === exported.state_counts[state]);
    if (exported.tenant_id !== scope.tenant || exported.batch_id !== batch.batch_id || exported.version !== batch.version || exported.item_count !== exported.items.length || !countsMatch || exported.items.map(item => item.row_id).join("\n") !== rows.join("\n")) throw new Error("BATCH_EXPORT_SCOPE_MISMATCH");
    return exported.items.length;
  }
  const [header, ...body] = parseQuotedCsv(text);
  if (header?.join("\n") !== batchExportHeaders.join("\n") || body.length !== rows.length || body.some((cells, index) => cells.length !== batchExportHeaders.length || cells[0] !== batch.batch_id || cells[1] !== String(batch.version) || cells[6] !== rows[index])) throw new Error("BATCH_EXPORT_SCOPE_MISMATCH");
  return body.length;
}
export async function downloadBatchResults(token: string, scope: RepeatScope, batch: Batch, format: "csv" | "json") {
  if (!safePrivateOrigin(window.location.origin) || !/^[\w.:-]+$/.test(batch.batch_id)) throw new Error("PRIVATE_DOWNLOAD_INVALID");
  const query = new URLSearchParams({ path: `/v1/batches/${batch.batch_id}/export`, version: String(batch.version), format });
  const response = await privateRequestFetch(token, `/api/cpdi-private?${query}`, { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(30_000) });
  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { error?: { code?: unknown } } | null;
    const code = payload?.error?.code;
    throw new PrivateRequestError(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PRIVATE_HTTP_${response.status}`, response.status);
  }
  const bytes = await response.arrayBuffer();
  const rows = await verifyBatchExport(batch, scope, format, bytes, response.headers.get("etag"));
  const filename = batchExportFilename(batch, format);
  const url = URL.createObjectURL(new Blob([bytes], { type: format === "csv" ? "text/csv;charset=utf-8" : "application/json" }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = filename; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  return { filename, rows };
}
export const watchSchema = z.strictObject({
  watch_id: text,
  tenant_id: text,
  version: positive,
  title: text,
  case_id: text,
  owner: text,
  policy_version: text,
  interval_hours: positive,
  freshness_hours: positive,
  enabled: z.boolean(),
  next_due: time,
  last_attempt: time.nullable(),
  last_success: time.nullable(),
  last_error: text.nullable(),
  source_revisions: z.record(text, text),
  activity: z.enum([
    "paused",
    "never_succeeded",
    "current",
    "overdue",
    "failed",
  ]),
});
const collectionSchema = z.strictObject({
  source_identity: text,
  comparison_key: text,
  revision: text,
  complete: z.boolean(),
  accepted: z.boolean(),
  records: z.record(text, text.regex(/^[a-f0-9]{64}$/)),
});
const refreshSchema = z.strictObject({
  case_id: text,
  case_revision: positive,
  observed_at: time,
  policy_version: text,
  collections: z.array(collectionSchema),
  shared_reuse: z.boolean(),
  source_calls: z.number().int().nonnegative(),
  source_cost: text,
  cost_currency: z.enum(["USD", "COP"]),
});
export const changeSchema = z.strictObject({
  change_id: text,
  watch_id: text,
  case_id: text,
  owner: text,
  version: positive,
  kind: z.enum(["evidence", "policy", "source_scope"]),
  before: refreshSchema,
  after: refreshSchema,
  added: z.array(text),
  changed: z.array(text),
  removed: z.array(text),
  unknown: z.array(text),
  state: z.enum(["open", "acknowledged"]),
  receipt: text.nullable(),
  acknowledged_by: text.nullable(),
  acknowledged_at: time.nullable(),
  created_at: time,
});
export const usageSchema = z.strictObject({
  operation_key: text,
  case_id: text,
  case_revision: positive,
  completed_at: time,
  units: z.number().int().min(0).max(1),
  shared_reuse: z.boolean(),
  source_calls: z.number().int().nonnegative(),
  source_cost: text,
  cost_currency: text,
});
export const repeatedRecordSchema = z.union([
  portfolioSchema,
  batchSchema,
  watchSchema,
  changeSchema,
]);
export const repeatPageSchema = <T extends z.ZodType>(item: T) =>
  z.strictObject({ items: z.array(item), next_cursor: text.nullable() });
export const portfolioCoverageSchema = z.strictObject({
  portfolio_id: text,
  tenant_id: text,
  portfolio_version: positive,
  members: z.array(z.strictObject({ case_id: text, watches: z.array(watchSchema) })).max(100),
});
export type PortfolioCoverage = z.infer<typeof portfolioCoverageSchema>;
/** Current watches of the saved portfolio, bound to its members and tenant. */
export async function readPortfolioWatches(token: string, scope: RepeatScope, portfolio: Portfolio) {
  const value = portfolioCoverageSchema.parse(await privateCaseRequest(token, `/v1/portfolios/${encodeURIComponent(portfolio.portfolio_id)}/watches`));
  if (value.tenant_id !== scope.tenant || value.portfolio_id !== portfolio.portfolio_id || value.members.some(member => member.watches.some(watch => watch.tenant_id !== scope.tenant || watch.case_id !== member.case_id))) throw new Error("REPEAT_SCOPE_MISMATCH");
  return value;
}
/** Watch definition for one saved portfolio member, bound to its retained case policy. */
export function memberWatchContent(work: Work, member: PortfolioMember) {
  if (work.case_id !== member.case_id) throw new Error("REPEAT_SCOPE_MISMATCH");
  if (work.kind !== "relationship" || !work.content.scope.policy_version.trim()) throw new Error("WATCH_SCOPE_INVALID");
  return {
    title: Array.from(`Monitoreo · ${work.title}`).slice(0, 160).join(""),
    case_id: member.case_id,
    owner: member.owner,
    policy_version: work.content.scope.policy_version,
    interval_hours: 24,
    freshness_hours: 48,
    enabled: true,
  };
}
export const usagePageSchema = repeatPageSchema(usageSchema).extend({
  policy: text,
});
export type Portfolio = z.infer<typeof portfolioSchema>;
export type PortfolioMember = z.infer<typeof portfolioMemberSchema>;
export type BatchPreview = z.infer<typeof previewSchema>;
export type Batch = z.infer<typeof batchSchema>;
export type Watch = z.infer<typeof watchSchema>;
export type Change = z.infer<typeof changeSchema>;
export type Usage = z.infer<typeof usageSchema>;
export type RepeatedRecord = z.infer<typeof repeatedRecordSchema>;
export type RepeatScope = { tenant: string; principal: string };

export const repeatLabels: Record<string, string> = {
  pending: "Pendiente",
  queued: "En cola",
  running: "En ejecución",
  completed: "Completado",
  succeeded: "Completado",
  partial: "Resultado parcial",
  failed: "Fallido",
  cancelled: "Cancelado",
  duplicate: "Misma revisión ya incluida",
  paused: "Pausado",
  never_succeeded: "Sin ejecución satisfactoria",
  current: "Dentro de la vigencia",
  overdue: "Revisión vencida",
  open: "Pendiente",
  acknowledged: "Reconocido",
  evidence: "Evidencia",
  policy: "Política",
  source_scope: "Alcance de fuente",
};
export function batchRows(input: string) {
  const rows = input
    .split(/\r?\n/)
    .map((value, index) => ({
      row_id: String(index + 1),
      case_id: value.trim(),
    }))
    .filter((row) => row.case_id);
  if (!rows.length || rows.length > 100) throw new Error("BATCH_ROWS_LIMIT");
  if (rows.some((row) => !/^[A-Za-z0-9][\w.:-]{0,159}$/.test(row.case_id)))
    throw new Error("BATCH_CASE_ID_INVALID");
  return rows;
}
function scopeCheck<T>(value: T, scope: RepeatScope): T {
  if (
    value &&
    typeof value === "object" &&
    "tenant_id" in value &&
    value.tenant_id !== scope.tenant
  )
    throw new Error("REPEAT_TENANT_MISMATCH");
  return value;
}
export async function repeatRead<T>(
  token: string,
  scope: RepeatScope,
  path: string,
  schema: z.ZodType<T>,
) {
  const value = schema.parse(await privateCaseRequest(token, path));
  scopeCheck(value, scope);
  if (
    value &&
    typeof value === "object" &&
    "items" in value &&
    Array.isArray(value.items)
  )
    value.items.forEach((item) => scopeCheck(item, scope));
  return value;
}
const markerSchema = z.strictObject({
  key: z.string().uuid(),
  digest: text.regex(/^[a-f0-9]{64}$/),
});
const markerKey = (scope: RepeatScope) =>
  `cpdi.repeat.operation.${scope.tenant}.${scope.principal}`;
export function repeatPending(scope: RepeatScope) {
  const raw = sessionStorage.getItem(markerKey(scope));
  return raw ? markerSchema.parse(JSON.parse(raw)) : null;
}
function clearPending(scope: RepeatScope, marker: z.infer<typeof markerSchema>) {
  const key = markerKey(scope);
  if (sessionStorage.getItem(key) === JSON.stringify(marker)) sessionStorage.removeItem(key);
}
function clean(value: unknown): unknown {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) return value.map(clean);
  if (value && typeof value === "object")
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, key === "import_file" ? item : clean(item)]),
    );
  return value;
}
export function repeatIntent(path: string, body: Record<string, unknown>) {
  const [, , collection, id, command] = path.split("/");
  const kind = {
    portfolios: "portfolio",
    batches: "batch",
    watches: "watch",
    changes: "change",
  }[collection ?? ""];
  if (!kind) throw new Error("REPEAT_COMMAND_INVALID");
  if (command === "execute" && kind === "batch")
    return {
      action: "batch.execute",
      body: { id, expected_version: body.expected_version ?? null, max_items: body.max_items ?? 10 },
    };
  if (command && kind === "batch" && ["cancel", "resume"].includes(command))
    return {
      action: "batch.command",
      body: { id, action: command, expected_version: body.expected_version },
    };
  if (command) throw new Error("REPEAT_COMMAND_INVALID");
  return {
    action: `${kind}.${id ? (kind === "change" ? "command" : "update") : "create"}`,
    body: id ? { id, ...body } : body,
  };
}
function recordPath(value: RepeatedRecord): string {
  if ("change_id" in value) return `/v1/changes/${value.change_id}`;
  if ("portfolio_id" in value) return `/v1/portfolios/${value.portfolio_id}`;
  if ("batch_id" in value) return `/v1/batches/${value.batch_id}`;
  return `/v1/watches/${value.watch_id}`;
}
async function readBack(
  token: string,
  scope: RepeatScope,
  saved: RepeatedRecord,
) {
  scopeCheck(saved, scope);
  const current = await repeatRead(
    token,
    scope,
    recordPath(saved),
    repeatedRecordSchema,
  );
  if (
    recordPath(current) !== recordPath(saved) ||
    current.version < saved.version
  )
    throw new Error("REPEAT_READBACK_MISMATCH");
  return current;
}
export async function repeatMutation<T extends RepeatedRecord>(
  token: string,
  scope: RepeatScope,
  path: string,
  input: Record<string, unknown>,
  schema: z.ZodType<T>,
  active: () => boolean = () => true,
): Promise<T> {
  const body = clean(input) as Record<string, unknown>,
    digest = await canonicalHash(repeatIntent(path, body));
  if (!active()) throw new Error("REPEAT_SCOPE_CHANGED");
  const pending = repeatPending(scope);
  if (pending && pending.digest !== digest)
    throw new Error("REPEAT_RECONCILE_PENDING");
  const marker = pending ?? { key: crypto.randomUUID(), digest };
  sessionStorage.setItem(markerKey(scope), JSON.stringify(marker));
  let saved: T;
  try {
    saved = scopeCheck(
      schema.parse(await privateCaseRequest(token, path, body, marker.key)),
      scope,
    );
  } catch (error) {
    if (
      active() && error instanceof Error &&
      /^(?:REPEAT_VERSION_CONFLICT|REPEAT_EXECUTION_ACTIVE|REPEAT_OWNER_INVALID|BATCH_PREVIEW_CHANGED|BATCH_INVALID_ROWS|WATCH_SCOPE_INVALID|WATCH_SUBJECT_IMMUTABLE|REQUEST_VALIDATION_FAILED|REQUEST_VALIDATION_ERROR|REPEAT_NOT_FOUND)$/.test(
        error.message,
      )
    )
      clearPending(scope, marker);
    throw error;
  }
  const current = schema.parse(await readBack(token, scope, saved));
  if (!active()) throw new Error("REPEAT_SCOPE_CHANGED");
  clearPending(scope, marker);
  return current;
}
export async function repeatReconcile(token: string, scope: RepeatScope, active: () => boolean = () => true) {
  if (!active()) throw new Error("REPEAT_SCOPE_CHANGED");
  const marker = repeatPending(scope);
  if (!marker) throw new Error("REPEAT_NO_PENDING_OPERATION");
  const saved = await repeatRead(
    token,
    scope,
    `/v1/repeat-operations/${marker.key}?request_sha256=${marker.digest}`,
    repeatedRecordSchema,
  );
  const result = await readBack(token, scope, saved);
  if (!active()) throw new Error("REPEAT_SCOPE_CHANGED");
  clearPending(scope, marker);
  return result;
}
