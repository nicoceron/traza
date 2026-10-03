// Isolated, clearly synthetic receipts; not live source or browser acceptance.
import { describe, expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { companyProcurementSchema, decimalTotal, formatCop, type CompanyProcurement } from "../src/company-procurement";
import { candidateOverview, promotedOverview, readState, reviewState, type ReadState } from "../src/company-overview";
import { CompanyProcurementReceipt, CompanyProcurementPanel } from "../src/components/CompanyProcurementPanel";
import { CompanyOverviewPanel } from "../src/components/CompanyOverviewPanel";
import { companyCandidateSchema, type CompanyCandidate } from "../src/components/CompanyDiscovery";
import type { WorkSummary } from "../src/workflows";

const digest = (letter: string) => letter.repeat(64);
const url = (path: string) => `https://www.datos.gov.co/${path}.json`;
const receipt = (role: string, path: string, query: boolean) => ({ role, url: url(path), query_sha256: query ? digest("a") : null, retrieved_at: "2026-10-02T12:00:00+00:00", body_sha256: digest("b"), size_bytes: 120 });
const contract = (id: string, account: number, classification: string, value: string | null, signed = "2025-02-10") => ({
  source_row_id: `row-${id}`, contract_id: `CO1.PCCNTR.SYN${id}`, provider_account: account, classification, signature_date: signed,
  buyer_identifier: "899999001", buyer_name: "SYNTHETIC PUBLIC BUYER", registered_value: value, value_status: value === null ? "missing" : "present", source_status: "Activo",
});

function covered(): CompanyProcurement {
  return companyProcurementSchema.parse({
    version: "company-procurement-join/1", join_id: "secop2-company-provider-bridge/1",
    directory_identity: { candidate_id: `company-candidate-${digest("c")}`, identifier_scheme: "NIT_CO_BASE", identifier_masked: "******222", source_ids: ["www.datos.gov.co:6cat-2gcs"], directory_revision_id: digest("d"), directory_observed_at: "2026-09-08T00:00:00+00:00", literal_name_conflict: false, binding: "exact_nit_base_of_accepted_directory_candidate" },
    cohort: { field: "fecha_de_firma", basis: "contract_signature_date", start_inclusive: "2025-01-01", end_exclusive: "2026-01-01", temporal_mode: "as_observed_source_snapshot" },
    outcome: "matched_contracts", identity_resolution: "exact",
    provider_accounts: [
      { account: 1, resolution: "exact", registered_on: "2020-03-01", records_in_cohort: 2, undated_records: 1 },
      { account: 2, resolution: "exact", registered_on: "2025-06-01", records_in_cohort: 2, undated_records: 0 },
    ],
    cardinality: { provider_registry_rows: 3, provider_rows_without_code: 1, provider_rows_unsupported_code: 0, provider_codes: 2, provider_codes_shared: 0, provider_codes_without_contracts_in_cohort: 0, contract_records_in_cohort: 4, contract_rows_returned: 4, max_records_per_provider_code: 2, matched_buyers: 1, rows_complete: true },
    counts: { matched_records: 3, unmatched: { contract_signed_before_provider_registration: 1, contract_signature_date_missing: 1 }, unresolved: { provider_code_shared_with_another_identifier: 0, provider_code_reverse_lookup_inconsistent: 0, provider_registration_date_missing: 0, temporal_split_requires_complete_rows: 0 } },
    registered_value: { status: "computed", amount: "4000900.5", currency: "COP", contracts: 3, withheld_reasons: [] },
    contracts: [
      contract("1001", 1, "matched", "1500000.5"), contract("1002", 1, "matched", "2500000", "2025-08-01"),
      contract("2001", 2, "contract_signed_before_provider_registration", "100", "2025-03-01"), contract("2002", 2, "matched", "900", "2025-07-15"),
    ],
    contracts_truncated: false,
    partition: { accepted: true, temporal_mode: "as_observed_source_snapshot", rows_updated_at: { "www.datos.gov.co:qmzu-gj57": 1790000000, "www.datos.gov.co:jbjy-vk9h": 1790000100 }, partition_receipt_sha256: digest("e"), schema_sha256: { "www.datos.gov.co:qmzu-gj57": digest("f"), "www.datos.gov.co:jbjy-vk9h": digest("1") } },
    responses: [
      receipt("registry_metadata_before", "api/views/qmzu-gj57", false), receipt("contracts_metadata_before", "api/views/jbjy-vk9h", false),
      receipt("provider_registry", "resource/qmzu-gj57", true), receipt("provider_reverse", "resource/qmzu-gj57", true),
      receipt("contract_groups", "resource/jbjy-vk9h", true), receipt("undated_contract_groups", "resource/jbjy-vk9h", true),
      receipt("contract_rows", "resource/jbjy-vk9h", true), receipt("registry_metadata_after", "api/views/qmzu-gj57", false),
      receipt("contracts_metadata_after", "api/views/jbjy-vk9h", false),
    ],
    limitations: ["Valor registrado de contratos en COP nominales según la fuente: no son pagos, facturación, ingresos ni participación de mercado."],
    checked_at: "2026-10-02T12:00:10+00:00", retention: "organization_projection_only",
    name_matching_used: false, auto_merge: false, revenue_inference: false, cache_status: "fetched",
  });
}
const candidate = (changes: Partial<CompanyCandidate> = {}): CompanyCandidate => companyCandidateSchema.parse({
  candidate_id: `company-candidate-${digest("c")}`, name: "SYNTHETIC PROCUREMENT FIXTURE SAS", identifier_masked: "******222", identifier_scheme: "NIT_CO_BASE",
  check_digit: null, check_digit_status: "not_declared_by_source", source_ids: ["www.datos.gov.co:6cat-2gcs"], source_years: [2024], source_revision_ids: [digest("d")],
  evidence_page_sha256: [digest("e")], observation_count: 1, literal_name_conflict: false, match_method: "exact_nit", identity_status: "source_observation_not_canonical", ...changes,
});
const review: WorkSummary = { case_id: "case-1", kind: "relationship", title: "Revisión sintética", revision: 3, owner: "admin-a", status: "approved", updated_at: "2026-10-01T10:00:00+00:00", updated_by: "admin-a" };
const idle = { status: "idle" } as const;
const html = (element: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(element);

describe("receipt-backed procurement join contract", () => {
  it("accepts an exact receipt and refuses incoherent totals, counts and source bindings", () => {
    const valid = covered();
    expect(valid.registered_value.amount).toBe("4000900.5");
    const tamper = (change: (copy: CompanyProcurement) => void) => { const copy = structuredClone(valid); change(copy); return companyProcurementSchema.safeParse(copy).success; };
    expect(tamper(copy => { copy.registered_value.amount = "4000900"; })).toBe(false);
    expect(tamper(copy => { copy.counts!.matched_records = 4; })).toBe(false);
    expect(tamper(copy => { copy.responses[2]!.url = "https://www.datos.gov.co/resource/p6dx-8zbt.json"; })).toBe(false);
    expect(tamper(copy => { copy.registered_value = { ...copy.registered_value, status: "withheld" }; })).toBe(false);
    expect(tamper(copy => { copy.cohort.end_exclusive = "2025-07-01"; })).toBe(false);
    expect(tamper(copy => { (copy as { revenue_inference: boolean }).revenue_inference = true; })).toBe(false);
  });

  it("sums and formats exact decimal literals without floating point", () => {
    expect(decimalTotal(["1500000.5", "2500000", "900"])).toBe("4000900.5");
    expect(decimalTotal(["9007199254740993", "0.01"])).toBe("9007199254740993.01");
    expect(decimalTotal(["1", "x"])).toBe("");
    expect(formatCop("4000900.5")).toBe("COP 4.000.900,5");
    expect(formatCop("9007199254740993")).toBe("COP 9.007.199.254.740.993");
  });
});

describe("procurement tab", () => {
  it("labels the registered contract value as never revenue and gives text equivalents", () => {
    const markup = html(createElement(CompanyProcurementReceipt, { result: covered() }));
    expect(markup).toContain("Valor registrado de contratos");
    expect(markup).toContain("COP 4.000.900,5");
    expect(markup).toContain("no son pagos, facturación ni ingresos");
    expect(markup).not.toMatch(/Ingresos (?:totales|por contratos)|Revenue|Facturación total/);
    expect(markup).toContain('role="region" aria-label="Conteos de la unión por motivo" tabindex="0"');
    expect(markup).toContain("Firmado antes del registro del código");
    expect(markup).toContain("fecha_de_firma");
    expect(markup).not.toContain("70001");
  });

  it("never shows a zero total for withheld, empty or unread joins", () => {
    const withheld = covered();
    withheld.registered_value = { status: "withheld", amount: null, currency: "COP", contracts: 3, withheld_reasons: ["PARTITION_EXCEEDS_VERIFIABLE_ROWS"] };
    const withheldMarkup = html(createElement(CompanyProcurementReceipt, { result: companyProcurementSchema.parse(withheld) }));
    expect(withheldMarkup).toContain("Retenido");
    expect(withheldMarkup).toContain("supera las 1.000 filas verificables");
    const empty = covered();
    empty.outcome = "no_matched_contracts_in_cohort";
    empty.counts!.matched_records = 0;
    empty.counts!.unmatched.contract_signed_before_provider_registration = 4;
    empty.contracts = empty.contracts.map(item => ({ ...item, classification: "contract_signed_before_provider_registration" as const }));
    empty.registered_value = { status: "no_matched_contracts", amount: null, currency: "COP", contracts: 0, withheld_reasons: [] };
    const emptyMarkup = html(createElement(CompanyProcurementReceipt, { result: companyProcurementSchema.parse(empty) }));
    expect(emptyMarkup).toContain("Sin contratos vinculados");
    for (const markup of [withheldMarkup, emptyMarkup]) expect(markup).not.toMatch(/COP 0(?![\d.,])/);
    const unread = html(createElement(CompanyProcurementPanel, { year: 2025, onYear: () => {}, state: idle, onRead: () => {}, disabled: false }));
    expect(unread).toContain("Contratación no consultada");
    expect(unread).toContain("no es un resultado vacío");
    const failed = html(createElement(CompanyProcurementPanel, { year: 2025, onYear: () => {}, state: { status: "error", code: "COMPANY_PROCUREMENT_PARTITION_UNVERIFIED" }, onRead: () => {}, disabled: false }));
    expect(failed).toContain("Reintentar");
    expect(failed).toContain("No se muestra un resultado parcial");
  });
});

describe("company overview states", () => {
  const ready = (data: CompanyProcurement): ReadState<CompanyProcurement> => ({ status: "ready", data });

  it("directory-only views state exact gaps and supported next actions, never zero financials", () => {
    const overview = candidateOverview({ candidate: candidate(), lookup: idle, procurement: idle, year: 2025, reviews: { status: "no_session" } });
    expect(overview.state).toBe("directory_only");
    const sections = Object.fromEntries(overview.sections.map(item => [item.id, item]));
    expect(sections.financials!.status).toBe("Sin evidencia financiera");
    expect(sections.financials!.action?.id).toBe("start_review");
    expect(sections.procurement!.action?.id).toBe("consult_procurement");
    expect(sections.supersociedades!.action?.id).toBe("consult_supersociedades");
    expect(sections.lists!.action?.id).toBe("screen_lists");
    const markup = html(createElement(CompanyOverviewPanel, { overview, onAction: () => {} }));
    expect(markup).toContain("Solo directorio");
    expect(markup).toContain("no se completan con ceros");
    expect(markup).not.toMatch(/\b0 (?:años|contratos)|COP 0/);
  });

  it("procurement-covered views cite the linked count and registered value with its basis", () => {
    const overview = candidateOverview({ candidate: candidate(), lookup: idle, procurement: ready(covered()), year: 2025, reviews: { status: "ready", items: [] } });
    expect(overview.state).toBe("procurement_covered");
    const procurement = overview.sections.find(item => item.id === "procurement")!;
    expect(procurement.detail).toContain("COP 4.000.900,5");
    expect(procurement.detail).toContain("no son pagos ni ingresos");
    expect(procurement.action?.id).toBe("change_cohort");
    expect(overview.sections.find(item => item.id === "review")!.action?.id).toBe("start_review");
  });

  it("ambiguous identities point to review, and existing reviews reopen or request documents", () => {
    const conflicting = candidateOverview({ candidate: candidate({ literal_name_conflict: true }), lookup: idle, procurement: idle, year: 2025, reviews: { status: "ready", items: [review] } });
    expect(conflicting.state).toBe("ambiguous_identity");
    expect(conflicting.sections.find(item => item.id === "identity")!.action?.id).toBe("reopen_review");
    expect(conflicting.sections.find(item => item.id === "financials")!.action?.id).toBe("request_documents");
    expect(conflicting.sections.find(item => item.id === "review")!.detail).toContain("Aprobado bajo política");
    const shared = covered();
    shared.identity_resolution = "partially_ambiguous";
    expect(candidateOverview({ candidate: candidate(), lookup: idle, procurement: ready(shared), year: 2025, reviews: { status: "no_session" } }).state).toBe("ambiguous_identity");
    const failed = candidateOverview({ candidate: candidate(), lookup: { status: "error", code: "HTTP_503" }, procurement: { status: "error", code: "COMPANY_PROCUREMENT_TIMEOUT" }, year: 2025, reviews: { status: "error", code: "PRIVATE_HTTP_503" } });
    expect(failed.sections.map(item => item.action?.id)).toEqual(expect.arrayContaining(["retry_supersociedades", "retry_procurement", "retry_reviews"]));
    expect(failed.sections.find(item => item.id === "procurement")!.detail).toContain("no equivale a cero contratos");
  });

  it("promoted entities distinguish financially covered, procurement-only and unverified identities", () => {
    expect(promotedOverview({ verifiedIdentifier: true, financialYears: [2023, 2024], relationships: 3, counterparties: 2 }).state).toBe("financially_covered");
    const procurementOnly = promotedOverview({ verifiedIdentifier: true, financialYears: [], relationships: 3, counterparties: 2 });
    expect(procurementOnly.state).toBe("procurement_covered");
    expect(procurementOnly.sections.find(item => item.id === "financials")!.status).toBe("Sin perfil financiero promovido");
    const identityOnly = promotedOverview({ verifiedIdentifier: true, financialYears: [], relationships: 0, counterparties: 0 });
    expect(identityOnly.state).toBe("identity_only");
    expect(identityOnly.sections.find(item => item.id === "procurement")!.status).toBe("No observada en la ventana promovida");
    expect(promotedOverview({ verifiedIdentifier: false, financialYears: [2024], relationships: 0, counterparties: 0 }).state).toBe("ambiguous_identity");
    const markup = html(createElement(CompanyOverviewPanel, { overview: identityOnly, onAction: () => {} }));
    expect(markup).toContain("Iniciar o reabrir desde el directorio");
    expect(markup).not.toMatch(/\b0 (?:años|relaciones)/);
  });

  it("an unrequested read is idle and failures keep only a safe code", () => {
    const query = { isFetching: false, isError: true, error: new Error("COMPANY_PROCUREMENT_TIMEOUT"), data: undefined };
    expect(readState(query, false)).toEqual({ status: "idle" });
    expect(readState(query, true)).toEqual({ status: "error", code: "COMPANY_PROCUREMENT_TIMEOUT" });
    expect(readState({ ...query, error: new Error("contains a secret value") }, true)).toEqual({ status: "error", code: "READ_FAILED" });
    expect(reviewState({ isFetching: false, isError: false, error: null, data: [review] }, false)).toEqual({ status: "no_session" });
    expect(reviewState({ isFetching: false, isError: false, error: null, data: [review] }, true)).toEqual({ status: "ready", items: [review] });
  });
});
