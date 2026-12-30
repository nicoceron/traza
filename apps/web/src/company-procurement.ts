import { z } from "zod";
import { publicJsonRead } from "./public-json";

/** Closed mirror of P20 OrganizationProcurement; the browser re-checks every receipt. */
export const FIRST_PROCUREMENT_YEAR = 2022;
export function currentProcurementYear(now: Date = new Date()): number {
  const year = Number(
    new Intl.DateTimeFormat("en-CA", { year: "numeric", timeZone: "America/Bogota" }).format(now),
  );
  return Number.isInteger(year) && year >= FIRST_PROCUREMENT_YEAR ? year : FIRST_PROCUREMENT_YEAR;
}
export function procurementYears(now: Date = new Date()): number[] {
  const latest = currentProcurementYear(now);
  return Array.from({ length: latest - FIRST_PROCUREMENT_YEAR + 1 }, (_, index) => latest - index);
}
export const PROCUREMENT_YEARS: readonly number[] = procurementYears();
const REGISTRY = "www.datos.gov.co:qmzu-gj57";
const CONTRACTS = "www.datos.gov.co:jbjy-vk9h";
const SOURCE_URLS = {
  registry_metadata_before: "https://www.datos.gov.co/api/views/qmzu-gj57.json",
  contracts_metadata_before: "https://www.datos.gov.co/api/views/jbjy-vk9h.json",
  provider_registry: "https://www.datos.gov.co/resource/qmzu-gj57.json",
  provider_reverse: "https://www.datos.gov.co/resource/qmzu-gj57.json",
  contract_groups: "https://www.datos.gov.co/resource/jbjy-vk9h.json",
  undated_contract_groups: "https://www.datos.gov.co/resource/jbjy-vk9h.json",
  contract_rows: "https://www.datos.gov.co/resource/jbjy-vk9h.json",
  registry_metadata_after: "https://www.datos.gov.co/api/views/qmzu-gj57.json",
  contracts_metadata_after: "https://www.datos.gov.co/api/views/jbjy-vk9h.json",
} as const;
type Role = keyof typeof SOURCE_URLS;
const roles = Object.keys(SOURCE_URLS) as [Role, ...Role[]];
const digest = z.string().regex(/^[a-f0-9]{64}$/);
const count = z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER);
const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/);
// A plain decimal literal from the server; it is never parsed through a float.
const amount = z.string().regex(/^(?:0|[1-9]\d{0,20})(?:\.\d{0,11}[1-9])?$/);
const codeResolution = z.enum(["exact", "provider_code_shared_with_another_identifier", "provider_code_reverse_lookup_inconsistent", "provider_registration_date_missing"]);
const withheldReason = z.enum(["PARTITION_EXCEEDS_VERIFIABLE_ROWS", "AGGREGATE_ROW_COUNT_MISMATCH", "MISSING_CONTRACT_ID", "DUPLICATE_CONTRACT_ID", "INCOMPLETE_REGISTERED_VALUE", "AGGREGATE_ROW_VALUE_MISMATCH"]);
const classification = z.union([z.enum(["matched", "contract_signed_before_provider_registration"]), codeResolution.exclude(["exact"])]);

export const companyProcurementSchema = z.strictObject({
  version: z.literal("company-procurement-join/1"),
  join_id: z.literal("secop2-company-provider-bridge/1"),
  directory_identity: z.strictObject({
    candidate_id: z.string().regex(/^company-candidate-[a-f0-9]{64}$/),
    identifier_scheme: z.literal("NIT_CO_BASE"),
    identifier_masked: z.string().regex(/^\*{6}\d{3}$/),
    source_ids: z.array(z.string().min(1)).min(1).max(5),
    directory_revision_id: digest,
    directory_observed_at: z.string().min(10).max(64),
    literal_name_conflict: z.boolean(),
    binding: z.literal("exact_nit_base_of_accepted_directory_candidate"),
  }),
  cohort: z.strictObject({
    field: z.literal("fecha_de_firma"), basis: z.literal("contract_signature_date"),
    start_inclusive: day, end_exclusive: day, temporal_mode: z.literal("as_observed_source_snapshot"),
  }),
  outcome: z.enum(["matched_contracts", "no_matched_contracts_in_cohort", "ambiguous_identity", "no_provider_code", "provider_code_bound_exceeded"]),
  identity_resolution: z.enum(["exact", "partially_ambiguous", "ambiguous", "not_observed", "unresolved"]),
  provider_accounts: z.array(z.strictObject({
    account: z.number().int().min(1).max(10), resolution: codeResolution, registered_on: day.nullable(),
    records_in_cohort: count, undated_records: count,
  })).max(10),
  cardinality: z.strictObject({
    provider_registry_rows: count, provider_rows_without_code: count, provider_rows_unsupported_code: count,
    provider_codes: count, provider_codes_shared: count.nullable(), provider_codes_without_contracts_in_cohort: count.nullable(),
    contract_records_in_cohort: count.nullable(), contract_rows_returned: count.max(1000).nullable(),
    max_records_per_provider_code: count.nullable(), matched_buyers: count.nullable(), rows_complete: z.boolean().nullable(),
  }),
  counts: z.strictObject({
    matched_records: count,
    unmatched: z.strictObject({ contract_signed_before_provider_registration: count, contract_signature_date_missing: count }),
    unresolved: z.strictObject({
      provider_code_shared_with_another_identifier: count, provider_code_reverse_lookup_inconsistent: count,
      provider_registration_date_missing: count, temporal_split_requires_complete_rows: count,
    }),
  }).nullable(),
  registered_value: z.strictObject({
    status: z.enum(["computed", "withheld", "no_matched_contracts", "not_applicable"]),
    amount: amount.nullable(), currency: z.literal("COP"), contracts: count.nullable(),
    withheld_reasons: z.array(withheldReason).max(6),
  }),
  contracts: z.array(z.strictObject({
    source_row_id: z.string().regex(/^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$/),
    contract_id: z.string().min(1).max(500).nullable(), provider_account: z.number().int().min(1).max(10),
    classification, signature_date: day, buyer_identifier: z.string().regex(/^\d{1,20}$/).nullable(),
    buyer_name: z.string().min(1).max(500).nullable(), registered_value: amount.nullable(),
    value_status: z.enum(["present", "missing", "invalid"]), source_status: z.string().min(1).max(500).nullable(),
  })).max(1000),
  contracts_truncated: z.boolean(),
  partition: z.strictObject({
    accepted: z.literal(true), temporal_mode: z.literal("as_observed_source_snapshot"),
    rows_updated_at: z.record(z.string(), z.number().int().positive()), partition_receipt_sha256: digest,
    schema_sha256: z.record(z.string(), digest),
  }),
  responses: z.array(z.strictObject({
    role: z.enum(roles), url: z.string(), query_sha256: digest.nullable(),
    retrieved_at: z.string().datetime({ offset: true }), body_sha256: digest, size_bytes: z.number().int().positive(),
  })).min(5).max(9),
  limitations: z.array(z.string().min(1)).min(1).max(12),
  checked_at: z.string().datetime({ offset: true }),
  retention: z.literal("organization_projection_only"),
  name_matching_used: z.literal(false), auto_merge: z.literal(false), revenue_inference: z.literal(false),
  cache_status: z.enum(["fetched", "reused"]),
}).superRefine((result, context) => {
  const issue = (message: string) => context.addIssue({ code: "custom", message });
  if (result.responses.some(item => item.url !== SOURCE_URLS[item.role] || (item.query_sha256 === null) !== item.role.includes("metadata"))) issue("Source receipt is not bound to its closed request");
  if (Object.keys(result.partition.rows_updated_at).sort().join() !== [CONTRACTS, REGISTRY].join() || Object.keys(result.partition.schema_sha256).sort().join() !== [CONTRACTS, REGISTRY].join()) issue("Partition must bind both sources");
  const start = Number(result.cohort.start_inclusive.slice(0, 4));
  if (!result.cohort.start_inclusive.endsWith("-01-01") || result.cohort.end_exclusive !== `${start + 1}-01-01`) issue("Cohort is not one calendar signature year");
  const value = result.registered_value;
  if ((value.status === "computed") !== (value.amount !== null) || (value.status === "withheld") !== (value.withheld_reasons.length > 0)) issue("Registered value status is inconsistent");
  if (result.counts === null) {
    if (result.contracts.length || result.provider_accounts.length || value.status !== "not_applicable") issue("Unread contracts cannot carry results");
    return;
  }
  const counts = result.counts;
  const unresolved = Object.values(counts.unresolved).reduce((sum, item) => sum + item, 0);
  if (counts.matched_records + counts.unmatched.contract_signed_before_provider_registration + unresolved !== result.cardinality.contract_records_in_cohort) issue("Counts do not partition the cohort");
  const accounts = new Set(result.provider_accounts.map(item => item.account));
  if (result.contracts.some(item => !accounts.has(item.provider_account)) || result.cardinality.contract_rows_returned !== result.contracts.length) issue("Contract rows are outside the receipt");
  if ((value.status === "no_matched_contracts") !== (counts.matched_records === 0)) issue("Registered value status is inconsistent");
  if (value.status === "computed") {
    const matched = result.contracts.filter(item => item.classification === "matched");
    if (matched.length !== counts.matched_records || value.contracts !== matched.length || decimalTotal(matched.map(item => item.registered_value ?? "x")) !== normalizeDecimal(value.amount ?? "")) issue("Registered value total is not the matched contract sum");
  }
});
export type CompanyProcurement = z.infer<typeof companyProcurementSchema>;
export type ProcurementContract = CompanyProcurement["contracts"][number];

/** Exact base-10 sum of decimal literals with BigInt; returns "" for an invalid literal. */
export function decimalTotal(values: string[]): string {
  let scale = 0;
  for (const value of values) {
    if (!/^\d+(?:\.\d+)?$/.test(value)) return "";
    scale = Math.max(scale, value.split(".")[1]?.length ?? 0);
  }
  const total = values.reduce((sum, value) => {
    const [whole, fraction = ""] = value.split(".");
    return sum + BigInt(`${whole}${fraction.padEnd(scale, "0")}`);
  }, 0n);
  const digits = total.toString().padStart(scale + 1, "0");
  return normalizeDecimal(scale ? `${digits.slice(0, -scale)}.${digits.slice(-scale)}` : digits);
}

export function normalizeDecimal(value: string): string {
  if (!/^\d+(?:\.\d*)?$/.test(value)) return "";
  const [whole, fraction = ""] = value.split(".");
  const trimmed = fraction.replace(/0+$/, "");
  return `${whole!.replace(/^0+(?=\d)/, "")}${trimmed ? `.${trimmed}` : ""}`;
}

/** es-CO grouping of an exact decimal literal; "registered value" is never rounded. */
export function formatCop(value: string): string {
  const [whole, fraction] = normalizeDecimal(value).split(".");
  return `COP ${whole!.replace(/\B(?=(\d{3})+(?!\d))/g, ".")}${fraction ? `,${fraction}` : ""}`;
}

export async function readCandidateProcurement(candidateId: string, year: number, signal: AbortSignal): Promise<CompanyProcurement> {
  if (!/^company-candidate-[a-f0-9]{64}$/.test(candidateId)) throw new Error("COMPANY_CANDIDATE_ID_INVALID");
  if (!procurementYears().includes(year)) throw new Error("COMPANY_PROCUREMENT_YEAR_UNSUPPORTED");
  const result = companyProcurementSchema.safeParse(await publicJsonRead(`/v1/organizations/candidates/${candidateId}/procurement`, { year: String(year) }, signal));
  if (!result.success || result.data.directory_identity.candidate_id !== candidateId || result.data.cohort.start_inclusive !== `${year}-01-01`) throw new Error("COMPANY_PROCUREMENT_RESPONSE_INVALID");
  return result.data;
}

export const classificationLabels: Record<ProcurementContract["classification"], string> = {
  matched: "Vinculado",
  contract_signed_before_provider_registration: "Firmado antes del registro del código",
  provider_code_shared_with_another_identifier: "Código compartido con otro identificador",
  provider_code_reverse_lookup_inconsistent: "Código sin verificación inversa",
  provider_registration_date_missing: "Registro sin fecha de creación",
};
export const withheldLabels: Record<z.infer<typeof withheldReason>, string> = {
  PARTITION_EXCEEDS_VERIFIABLE_ROWS: "La cohorte supera las 1.000 filas verificables por lectura.",
  AGGREGATE_ROW_COUNT_MISMATCH: "Los conteos agregados de la fuente no coinciden con las filas leídas.",
  MISSING_CONTRACT_ID: "Hay contratos vinculados sin identificador de contrato.",
  DUPLICATE_CONTRACT_ID: "Un identificador de contrato aparece en más de un registro.",
  INCOMPLETE_REGISTERED_VALUE: "Hay contratos vinculados sin valor registrado válido.",
  AGGREGATE_ROW_VALUE_MISMATCH: "La suma de la fuente no coincide con los valores leídos.",
};
export const outcomeLabels: Record<CompanyProcurement["outcome"], string> = {
  matched_contracts: "Contratos vinculados por NIT exacto",
  no_matched_contracts_in_cohort: "Sin contratos vinculados en la cohorte",
  ambiguous_identity: "Identidad SECOP ambigua: sin vínculo",
  no_provider_code: "Sin código de proveedor SECOP II para este NIT base",
  provider_code_bound_exceeded: "Demasiados códigos de proveedor: unión no ejecutada",
};
