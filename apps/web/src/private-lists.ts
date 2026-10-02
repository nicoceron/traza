import { z } from "zod";
import { readUtf8CsvFile } from "./tabular-intake";
import { canonicalHash } from "./opportunities";
import { PrivateRequestError, privateCaseRequest } from "./private-cases";

// Tenant-private customer lists. Every record is re-hashed and tenant checked; the
// browser keeps only operation markers (key/digest/action), never list content.
const id = z.string().min(1).max(160).regex(/^[A-Za-z0-9][A-Za-z0-9._:-]*$/);
const listId = z.string().min(7).max(160).regex(/^plist_[A-Za-z0-9._:-]+$/);
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
const instant = z.string().datetime({ offset: true });
const count = z.number().int().nonnegative();
export const purposes = { counterparty_review: "Revisión de contrapartes", supplier_exclusion: "Exclusión de proveedores", customer_exclusion: "Exclusión de clientes", conflict_of_interest: "Conflictos de interés declarados" } as const;
export const importFields = { identifier: "NIT de persona jurídica", primary_name: "Nombre o razón social", alias: "Alias (separa varios con |)", category: "Categoría", private_note: "Nota privada", source_reference: "Referencia interna", valid_until: "Vigente hasta", ignore: "No importar" } as const;
const fieldSchema = z.enum(["identifier", "primary_name", "alias", "category", "private_note", "source_reference", "valid_until", "ignore"]);
export const metadataSchema = z.strictObject({ name: z.string().min(3).max(120), purpose_code: z.enum(["counterparty_review", "supplier_exclusion", "customer_exclusion", "conflict_of_interest"]), legal_basis: z.string().min(10).max(1000), owner_id: id, review_cadence_days: z.number().int().min(7).max(730), retain_until: day });
export const revisionSchema = z.strictObject({ schema_version: z.literal("private-list/1"), tenant_id: id, list_id: listId, revision: z.number().int().positive(), status: z.enum(["active", "retired"]), metadata: metadataSchema, content_version: count, manifest_sha256: digest.nullable(), active_entries: count.max(5000), reviewed_at: instant, review_due_on: day, change: z.enum(["created", "updated", "reviewed", "retired", "content"]), reason: z.string().min(3).max(1000), updated_by: id, updated_at: instant, previous_sha256: digest.nullable(), sha256: digest });
const identifierSchema = z.strictObject({ scheme: z.literal("co_nit"), value: z.string().regex(/^[89]\d{8}$/), check_digit: z.string().regex(/^\d$/), check_digit_status: z.enum(["declared_valid", "calculated_not_declared"]) });
const contentSchema = z.strictObject({ identifier: identifierSchema.nullable(), primary_name: z.string().min(2).max(300), aliases: z.array(z.string().max(300)).max(10), category: z.string().min(1).max(80), private_note: z.string().max(1000), source_reference: z.string().max(200), valid_until: day.nullable() });
export const entrySchema = z.strictObject({ schema_version: z.literal("private-list-entry/1"), tenant_id: id, list_id: listId, entry_id: id, revision: z.number().int().positive(), list_version: z.number().int().positive(), status: z.enum(["active", "removed"]), key_sha256: digest, content: contentSchema.nullable(), removal_reason: z.string().nullable(), added_by: id, updated_by: id, updated_at: instant, previous_sha256: digest.nullable(), sha256: digest });
const receiptSchema = z.strictObject({ file_sha256: digest, file_bytes: count, rows_total: count, delimiter: z.enum([",", ";", "\t"]), has_header: z.boolean(), mapping: z.array(fieldSchema), mode: z.enum(["append", "replace"]), skipped: z.array(z.strictObject({ row: z.number().int().positive(), codes: z.array(z.string()) })).max(200), skipped_total: count, preview_sha256: digest });
export const versionSchema = z.strictObject({ schema_version: z.literal("private-list-version/1"), tenant_id: id, list_id: listId, version: z.number().int().positive(), list_revision: z.number().int().positive(), source: z.enum(["import", "edit"]), active_entries: count, added: count, updated: count, removed: count, manifest_sha256: digest, import_receipt: receiptSchema.nullable(), reason: z.string(), created_by: id, created_at: instant, previous_sha256: digest.nullable(), sha256: digest });
const commandSchema = z.strictObject({ list: revisionSchema, version: versionSchema.nullable() });
const listPageSchema = z.strictObject({ items: z.array(revisionSchema).max(50), next_cursor: z.string().nullable() });
const versionPageSchema = z.strictObject({ items: z.array(versionSchema).max(50), next_cursor: z.string().nullable() });
const entryPageSchema = z.strictObject({ list_id: listId, version: count, items: z.array(entrySchema).max(50), next_cursor: z.string().nullable() });
const historySchema = z.strictObject({ items: z.array(entrySchema).max(50) });
const rowSchema = z.strictObject({ row: z.number().int().positive(), action: z.enum(["new", "update", "unchanged", "error"]), entry_id: id.nullable(), key_kind: z.enum(["co_nit", "name"]).nullable(), identifier: z.string().nullable(), primary_name: z.string().nullable(), errors: z.array(z.string()), notes: z.array(z.string()) });
export const previewSchema = z.strictObject({ list_id: listId, base_version: count, file_sha256: digest, file_bytes: count, rows_total: count, delimiter: z.enum([",", ";", "\t"]), has_header: z.boolean(), columns: z.array(z.strictObject({ index: count, header: z.string(), proposed: fieldSchema, samples: z.array(z.string()).max(3) })).max(20), mapping: z.array(fieldSchema).max(20), mapping_proposed: z.boolean(), mode: z.enum(["append", "replace"]), default_category: z.string().nullable(), counts: z.strictObject({ new: count, update: count, unchanged: count, error: count, remove: count, notes: count }), rows: z.array(rowSchema).max(250), rows_truncated: z.boolean(), removals: z.array(z.strictObject({ entry_id: id, identifier: z.string().nullable(), primary_name: z.string() })).max(200), removals_truncated: z.boolean(), resulting_active_entries: count, blockers: z.array(z.string()), preview_sha256: digest });
const exportSchema = z.strictObject({ list_id: listId, version: z.number().int().positive(), manifest_sha256: digest, filename: z.string().regex(/^[a-z0-9._-]{1,120}\.csv$/), content_type: z.literal("text/csv; charset=utf-8"), rows: count, neutralized_cells: count, csv: z.string() });
const stateSchema = z.enum(["current", "superseded", "list_retired", "list_expired", "review_overdue", "entry_expired", "owner_unavailable"]);
const affectedSchema = z.strictObject({ list_id: listId, current_version: count, items: z.array(z.strictObject({ case_id: id, case_revision: z.number().int().positive(), title: z.string(), check_id: id, required: z.boolean(), used_version: count, state: stateSchema })).max(50), next_cursor: z.string().nullable() });
export const listUseSchema = z.strictObject({ check_id: id, list_id: listId, required: z.boolean(), used_version: count, current_version: count, state: stateSchema });
const candidateSchema = z.strictObject({ entry_id: id, entry_revision: z.number().int().positive(), entry_sha256: digest, method: z.enum(["exact_identifier", "normalized_name", "normalized_alias"]), matched_value: z.string(), primary_name: z.string(), category: z.string(), identifier_masked: z.string().nullable(), identifier_conflict: z.boolean(), valid_until: day.nullable() });
export const matchSchema = z.strictObject({ schema_version: z.literal("private-list-match/1"), subject: z.strictObject({ subject_id: z.string(), name: z.string(), identifier_masked: z.string(), check_digit: z.string().nullable(), check_digit_status: z.enum(["source_declared_checksum_valid", "not_declared_by_source"]) }), list: z.strictObject({ list_id: listId, name: z.string(), purpose_code: metadataSchema.shape.purpose_code, list_revision: z.number().int().positive(), version: count, manifest_sha256: digest.nullable(), active_entries: count, expired_entries_excluded: count, review_due_on: day, review_overdue: z.boolean(), retain_until: day }), status: z.enum(["exact_identifier_match", "name_candidates_require_review", "no_match_in_version", "unavailable"]), reason: z.string().nullable(), candidates: z.array(candidateSchema).max(20), truncated: z.boolean(), normalization: z.literal("private-list-names/1"), not_checked: z.array(z.string()), clearance: z.literal(false), auto_merge: z.literal(false), checked_at: instant, valid_until: instant.nullable() });
export type PrivateList = z.infer<typeof revisionSchema>;
export type ListMetadata = z.infer<typeof metadataSchema>;
export type ListVersion = z.infer<typeof versionSchema>;
export type ListEntry = z.infer<typeof entrySchema>;
export type ImportPreview = z.infer<typeof previewSchema>;
export type ImportField = z.infer<typeof fieldSchema>;
export type ListUse = z.infer<typeof listUseSchema>;
export type ListMatch = z.infer<typeof matchSchema>;
export type EntryDraft = { identifier: string; primary_name: string; aliases: string[]; category: string; private_note: string; source_reference: string; valid_until: string };
export type ImportBody = { expected_version: number; csv_text: string; delimiter: "," | ";" | "\t"; has_header: boolean; mapping: ImportField[] | null; mode: "append" | "replace"; default_category: string | null };
export type ListCommand =
  | { action: "create"; body: { metadata: ListMetadata; reason: string } }
  | { action: `change:${string}`; body: { expected_revision: number; action: "update" | "confirm_review" | "retire"; metadata: ListMetadata | null; reason: string } }
  | { action: `edit:${string}`; body: { expected_version: number; action: "upsert" | "remove"; entry_id: string | null; entry: EntryDraft | null; reason: string } }
  | { action: `import:${string}`; body: ImportBody & { mapping: ImportField[]; skip_invalid_rows: boolean; preview_sha256: string; reason: string } };

export const stateLabels = { current: "Vigente en la versión usada", superseded: "La lista cambió: vuelve a verificar", list_retired: "Lista retirada", list_expired: "Retención de la lista vencida", review_overdue: "Revisión del responsable vencida", entry_expired: "La entrada coincidente venció", owner_unavailable: "El responsable de la lista ya no tiene acceso activo" } as const;
export const matchLabels = { exact_identifier_match: "Coincidencia exacta de NIT por revisar", name_candidates_require_review: "Coincidencia de nombre por revisar", no_match_in_version: "Sin coincidencia en la versión", unavailable: "Lista no disponible" } as const;
export const methodLabels = { exact_identifier: "NIT exacto", normalized_name: "Nombre normalizado", normalized_alias: "Alias normalizado" } as const;
export const codeLabels: Record<string, string> = {
  ROW_NAME_REQUIRED: "Falta el nombre", ROW_CATEGORY_REQUIRED: "Falta la categoría", ROW_NIT_INVALID: "NIT con caracteres no válidos", ROW_NIT_FORMAT: "Separa el dígito de verificación con guion", ROW_NIT_OUTSIDE_SCOPE: "Solo NIT de persona jurídica (9 dígitos que inician en 8 o 9)", ROW_DV_MISMATCH: "El dígito de verificación no corresponde al NIT", ROW_DUPLICATE_KEY: "Otra fila tiene la misma identidad; no se fusionan", ROW_COLUMN_COUNT: "La fila no tiene el mismo número de columnas", ROW_VALID_UNTIL_INVALID: "Fecha no válida (AAAA-MM-DD o DD/MM/AAAA)", ROW_VALID_UNTIL_PAST: "La vigencia ya terminó", ROW_ALIAS_LIMIT: "Más de 10 alias", ROW_FIELD_REPEATED: "Un campo aparece en dos columnas", ROW_TEXT_UNSAFE: "Contiene caracteres de control o de dirección", ROW_TEXT_TOO_LONG: "Texto demasiado largo", ROW_TEXT_TOO_SHORT: "Nombre o alias demasiado corto", ROW_NAMES_INVALID: "Nombre sin letras o alias repetido", ROW_INVALID: "Fila no válida",
  NIT_FORMAT_NORMALIZED: "NIT normalizado", DV_CALCULATED_NOT_DECLARED: "Dígito calculado; el archivo no lo declaraba", NAME_WHITESPACE_NORMALIZED: "Espacios normalizados", VALID_UNTIL_REFORMATTED: "Fecha convertida a AAAA-MM-DD", DEFAULT_CATEGORY_APPLIED: "Categoría predeterminada aplicada", FORMULA_PREFIX_NEUTRALIZED_ON_EXPORT: "Empieza como fórmula; se guarda como texto y se neutraliza al exportar", FORMULA_ESCAPE_REMOVED: "Se retiró el apóstrofo de una exportación neutralizada",
  MAPPING_CONFIRMATION_REQUIRED: "Confirma la asignación de columnas", PRIMARY_NAME_UNMAPPED: "Asigna una columna al nombre", ERROR_ROWS_PRESENT: "Hay filas con errores", REPLACE_REQUIRES_VALID_FILE: "Reemplazar exige un archivo sin errores", ENTRY_LIMIT: "Supera 5.000 entradas activas", NO_CHANGES: "El archivo no cambia la lista",
};

export const single = (value: string) => value.normalize("NFC").trim().split(/\s+/).filter(Boolean).join(" ");
export const multiline = (value: string) => value.normalize("NFC").replace(/\r\n|\r/g, "\n").split("\n").map(line => line.trim()).join("\n").trim();
const cleanMetadata = (value: ListMetadata): ListMetadata => metadataSchema.parse({ ...value, name: single(value.name), legal_basis: multiline(value.legal_basis) });
const cleanDraft = (value: EntryDraft): EntryDraft => ({ identifier: value.identifier.trim(), primary_name: value.primary_name.trim(), aliases: value.aliases.map(alias => alias.trim()), category: value.category.trim(), private_note: value.private_note.trim(), source_reference: value.source_reference.trim(), valid_until: value.valid_until.trim() });
/** Mirrors the P01 body exactly (defaults included) so the operation digest reconciles. */
export function normalizeCommand(command: ListCommand): ListCommand {
  if (command.action === "create") return { action: "create", body: { metadata: cleanMetadata(command.body.metadata), reason: multiline(command.body.reason) } };
  if (command.action.startsWith("change:")) { const body = command.body as Extract<ListCommand, { action: `change:${string}` }>["body"]; return { action: command.action as `change:${string}`, body: { ...body, metadata: body.metadata ? cleanMetadata(body.metadata) : null, reason: multiline(body.reason) } }; }
  if (command.action.startsWith("edit:")) { const body = command.body as Extract<ListCommand, { action: `edit:${string}` }>["body"]; return { action: command.action as `edit:${string}`, body: { ...body, entry: body.entry ? cleanDraft(body.entry) : null, reason: multiline(body.reason) } }; }
  const body = command.body as Extract<ListCommand, { action: `import:${string}` }>["body"];
  return { action: command.action as `import:${string}`, body: { ...body, default_category: body.default_category ? single(body.default_category) : null, reason: multiline(body.reason) } };
}

async function verified<T extends { sha256: string; tenant_id: string }>(value: T, tenant: string, code: string) {
  const { sha256, ...payload } = value;
  if (value.tenant_id !== tenant || await canonicalHash(payload) !== sha256) throw new Error(code);
  return value;
}
export const validateList = async (raw: unknown, tenant: string) => verified(revisionSchema.parse(raw), tenant, "PRIVATE_LIST_INTEGRITY_INVALID");
export const validateVersion = async (raw: unknown, tenant: string) => verified(versionSchema.parse(raw), tenant, "PRIVATE_LIST_INTEGRITY_INVALID");
export const validateEntry = async (raw: unknown, tenant: string) => verified(entrySchema.parse(raw), tenant, "PRIVATE_LIST_INTEGRITY_INVALID");
async function validateCommand(raw: unknown, tenant: string) {
  const value = commandSchema.parse(raw); await validateList(value.list, tenant);
  if (value.version) { await validateVersion(value.version, tenant); if (value.version.list_id !== value.list.list_id || value.version.version !== value.list.content_version || value.version.manifest_sha256 !== value.list.manifest_sha256) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH"); }
  return value;
}
const base = (list: string) => `/v1/private-lists/${listId.parse(list)}`;
export async function listLists(token: string, tenant: string, cursor = "") {
  const page = listPageSchema.parse(await privateCaseRequest(token, `/v1/private-lists?${new URLSearchParams({ limit: "20", ...(cursor ? { cursor } : {}) })}`));
  return { ...page, items: await Promise.all(page.items.map(item => validateList(item, tenant))) };
}
export async function readList(token: string, tenant: string, list: string, revision?: number) {
  const value = await validateList(await privateCaseRequest(token, `${base(list)}${revision ? `?revision=${revision}` : ""}`), tenant);
  if (value.list_id !== list || (revision && value.revision !== revision)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return value;
}
export async function listHistory(token: string, tenant: string, list: string, before?: string) {
  const page = listPageSchema.parse(await privateCaseRequest(token, `${base(list)}/history?${new URLSearchParams({ limit: "20", ...(before ? { before } : {}) })}`));
  const items = await Promise.all(page.items.map(item => validateList(item, tenant)));
  if (items.some(item => item.list_id !== list)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function listVersions(token: string, tenant: string, list: string, before?: string, limit = 20) {
  const page = versionPageSchema.parse(await privateCaseRequest(token, `${base(list)}/versions?${new URLSearchParams({ limit: String(limit), ...(before ? { before } : {}) })}`));
  const items = await Promise.all(page.items.map(item => validateVersion(item, tenant)));
  if (items.some(item => item.list_id !== list)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return { ...page, items };
}
/** Search text is sent in the body: it never appears in a URL, history entry or access log. */
export async function searchEntries(token: string, tenant: string, list: string, query: string, cursor = "", version?: number) {
  const page = entryPageSchema.parse(await privateCaseRequest(token, `${base(list)}/entries/search`, { version: version ?? null, query: query.trim(), cursor, limit: 25 }, crypto.randomUUID()));
  const items = await Promise.all(page.items.map(item => validateEntry(item, tenant)));
  if (page.list_id !== list || items.some(item => item.list_id !== list || item.status !== "active")) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return { ...page, items };
}
export async function entryHistory(token: string, tenant: string, list: string, entry: string) {
  id.parse(entry);
  const page = historySchema.parse(await privateCaseRequest(token, `${base(list)}/entries/${entry}/history`));
  const items = await Promise.all(page.items.map(item => validateEntry(item, tenant)));
  if (items.some(item => item.list_id !== list || item.entry_id !== entry)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return items;
}
export async function previewImport(token: string, list: string, body: ImportBody) {
  const result = previewSchema.parse(await privateCaseRequest(token, `${base(list)}/imports/preview`, { ...body, default_category: body.default_category ? single(body.default_category) : null }, crypto.randomUUID()));
  if (result.list_id !== list || result.base_version !== body.expected_version || (body.mapping && result.mapping.join() !== body.mapping.join())) throw new Error("PRIVATE_LIST_PREVIEW_MISMATCH");
  return result;
}
export async function affectedCases(token: string, list: string, cursor = "") {
  const page = affectedSchema.parse(await privateCaseRequest(token, `${base(list)}/affected-cases?${new URLSearchParams({ limit: "20", ...(cursor ? { cursor } : {}) })}`));
  if (page.list_id !== list) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  return page;
}
/** Audited server export of one exact version; formula cells arrive neutralized. */
export async function exportVersion(token: string, list: string, version: number) {
  const file = exportSchema.parse(await privateCaseRequest(token, `${base(list)}/exports`, { version }, crypto.randomUUID()));
  if (file.list_id !== list || file.version !== version) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  const url = URL.createObjectURL(new Blob([file.csv], { type: file.content_type }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = file.filename; anchor.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  return file;
}
/** Reads a local CSV strictly as UTF-8; UTF-16 or undecodable bytes are rejected, never guessed. */
export function readCsvFile(file: Blob) {
  return readUtf8CsvFile(file, 512 * 1024, "PRIVATE_LIST");
}

const storageKey = (tenant: string, actor: string) => `cpdi-private-list-operation:${tenant}:${actor}`;
const markerSchema = z.strictObject({ key: z.string().uuid(), digest, action: z.string().min(1).max(200) });
export function pendingList(tenant: string, actor: string) { const raw = sessionStorage.getItem(storageKey(tenant, actor)); return raw ? markerSchema.parse(JSON.parse(raw)) : null; }
const requireCurrent = (current: () => boolean) => { if (!current()) throw new Error("PRIVATE_LIST_SESSION_CHANGED"); };
const clearListOperation = (key: string, marker: z.infer<typeof markerSchema>) => { if (sessionStorage.getItem(key) === JSON.stringify(marker)) sessionStorage.removeItem(key); };
const definitive = /^(?:PRIVATE_LIST_(?:VERSION_CONFLICT|PREVIEW_CHANGED|IMPORT_BLOCKED|ENTRY_INVALID|ENTRY_DUPLICATE|ENTRY_REMOVED|ENTRY_NOT_FOUND|ENTRY_LIMIT|UNCHANGED|PURPOSE_IMMUTABLE|OWNER_INVALID|RETENTION_INVALID|RETIRED|EXPIRED|NOT_FOUND|MAPPING_INVALID|ENCODING_INVALID|CSV_INVALID|IMPORT_TOO_LARGE|IMPORT_SHAPE_INVALID|IMPORT_EMPTY)|REQUEST_VALIDATION_FAILED)$/;
async function readback(token: string, tenant: string, saved: z.infer<typeof commandSchema>, current: () => boolean) {
  const list = await readList(token, tenant, saved.list.list_id, saved.list.revision);
  requireCurrent(current);
  if (list.sha256 !== saved.list.sha256) throw new Error("PRIVATE_LIST_READBACK_MISMATCH");
  if (saved.version) {
    const page = await listVersions(token, tenant, saved.list.list_id, String(saved.version.version + 1), 1);
    requireCurrent(current);
    if (page.items[0]?.sha256 !== saved.version.sha256) throw new Error("PRIVATE_LIST_READBACK_MISMATCH");
  }
  return saved;
}
export async function mutateList(token: string, tenant: string, actor: string, input: ListCommand, current: () => boolean = () => true) {
  requireCurrent(current);
  const command = normalizeCommand(input), hash = await canonicalHash(command), key = storageKey(tenant, actor);
  requireCurrent(current);
  const pending = pendingList(tenant, actor);
  if (pending && (pending.digest !== hash || pending.action !== command.action)) throw new Error("PRIVATE_LIST_RECONCILE_REQUIRED");
  const marker = pending ?? { key: crypto.randomUUID(), digest: hash, action: command.action };
  sessionStorage.setItem(key, JSON.stringify(marker));
  const [operation, list] = command.action.split(":");
  const path = operation === "create" ? "/v1/private-lists" : operation === "change" ? base(list!) : operation === "edit" ? `${base(list!)}/entries` : `${base(list!)}/imports`;
  let saved: z.infer<typeof commandSchema>;
  try { saved = await validateCommand(await privateCaseRequest(token, path, command.body, marker.key), tenant); }
  catch (failure) {
    requireCurrent(current);
    if (failure instanceof PrivateRequestError && [400, 409, 422].includes(failure.status) && definitive.test(failure.message)) {
      let absent = false;
      try { await privateCaseRequest(token, `/v1/private-list-operations/${marker.key}?request_sha256=${marker.digest}`); }
      catch (lookup) { absent = lookup instanceof PrivateRequestError && lookup.status === 404 && lookup.message === "PRIVATE_LIST_OPERATION_NOT_FOUND"; }
      requireCurrent(current); if (absent) clearListOperation(key, marker);
    }
    throw failure;
  }
  requireCurrent(current);
  if (saved.list.updated_by !== actor || (list ? saved.list.list_id !== list : saved.list.revision !== 1) || ((operation === "edit" || operation === "import") && !saved.version)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  const result = await readback(token, tenant, saved, current);
  requireCurrent(current); clearListOperation(key, marker); return result;
}
export async function reconcileList(token: string, tenant: string, actor: string, current: () => boolean = () => true) {
  requireCurrent(current);
  const pending = pendingList(tenant, actor); if (!pending) throw new Error("PRIVATE_LIST_PENDING_REQUIRED");
  const saved = await validateCommand(await privateCaseRequest(token, `/v1/private-list-operations/${pending.key}?request_sha256=${pending.digest}`), tenant);
  requireCurrent(current);
  const [, list] = pending.action.split(":");
  if (saved.list.updated_by !== actor || (list && saved.list.list_id !== list)) throw new Error("PRIVATE_LIST_SCOPE_MISMATCH");
  const result = await readback(token, tenant, saved, current);
  requireCurrent(current); clearListOperation(storageKey(tenant, actor), pending); return result;
}
export const listErrorText: Record<string, string> = {
  PRIVATE_LIST_VERSION_CONFLICT: "La lista cambió mientras la editabas. Vuelve a abrirla; tu borrador sigue en pantalla.",
  PRIVATE_LIST_PREVIEW_CHANGED: "El archivo, la asignación o la lista cambiaron después de la vista previa. Genera una vista previa nueva.",
  PRIVATE_LIST_IMPORT_BLOCKED: "La importación tiene bloqueos. Revisa la vista previa antes de confirmar.",
  PRIVATE_LIST_ENTRY_DUPLICATE: "Ya existe una entrada con esa identidad. Edítala en lugar de crear otra.",
  PRIVATE_LIST_ENTRY_INVALID: "La entrada no es válida. Revisa NIT, nombre, categoría y vigencia.",
  PRIVATE_LIST_UNCHANGED: "No hay cambios que guardar.",
  PRIVATE_LIST_PURPOSE_IMMUTABLE: "El propósito de una lista no cambia. Crea otra lista para otro propósito.",
  PRIVATE_LIST_OWNER_INVALID: "El responsable debe ser un miembro activo del espacio.",
  PRIVATE_LIST_RETENTION_INVALID: "La retención debe terminar entre hoy y diez años.",
  PRIVATE_LIST_RETIRED: "La lista está retirada; su contenido ya no se usa ni se edita.",
  PRIVATE_LIST_CONTENT_PURGED: "El contenido de las entradas fue eliminado. Consulta el recibo de conservación.",
  PRIVATE_LIST_EXPIRED: "Terminó el plazo de retención: el contenido ya no se muestra ni se usa. Solo puede retirarse.",
  PRIVATE_LIST_ENCODING_INVALID: "El archivo no es texto UTF-8 seguro. Guárdalo como CSV UTF-8 y vuelve a intentarlo.",
  PRIVATE_LIST_IMPORT_TOO_LARGE: "El archivo supera 512 KiB o 5.000 filas.",
  PRIVATE_LIST_CSV_INVALID: "El archivo no es un CSV válido (revisa comillas y separador).",
  PRIVATE_LIST_IMPORT_SHAPE_INVALID: "Una fila supera 20 columnas o 1.000 caracteres por celda.",
  PRIVATE_LIST_RECONCILE_REQUIRED: "Hay una operación pendiente de comprobar. Recupera su recibo antes de hacer otro cambio.",
  PRIVATE_LIST_ENTRY_LIMIT: "Una lista admite como máximo 5.000 entradas activas.",
  PERMISSION_DENIED: "Tu rol no permite esta acción sobre listas privadas.",
};
