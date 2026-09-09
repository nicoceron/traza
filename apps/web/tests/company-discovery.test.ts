import { describe, expect, it } from "vitest";
import { promotedCompanySearchParameters } from "../src/components/CompanyDiscoverySearch";
import { companyCandidateSchema, companyDiscoverySchema } from "../src/components/CompanyDiscovery";
import { CompanyDiscoveryCoverage, companyCheckDigitLabel } from "../src/components/CompanyDiscoveryCoverage";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

describe("promoted company search parameters (pure contract tests, not live acceptance)", () => {
  it("sends the production namespace for an identifier instead of name search", () => {
    expect(promotedCompanySearchParameters("800.123.456")).toEqual({
      query: "800123456", identifier_scheme: "NIT_CO", entity_types: ["legal_entity"], limit: 12,
    });
  });
  it("preserves every supplied identifier digit without guessing the base/DV split", () => {
    expect(promotedCompanySearchParameters("800.123.456-7").query).toBe("8001234567");
  });
  it("does not rewrite names into identities or delete company suffixes", () => {
    expect(promotedCompanySearchParameters("  Empresa 123 S.A.S.  ")).toEqual({
      query: "Empresa 123 S.A.S.", entity_types: ["legal_entity"], limit: 12,
    });
  });
});

const root = fileURLToPath(new URL("../../../", import.meta.url));
const directoryAvailable = existsSync(`${root}/.venv/bin/python`) && existsSync(`${root}/artifacts/company-directory-20260908/directory.sqlite`);
describe.skipIf(!directoryAvailable)("real retained company directory consumer (no HTTP or source substitutions)", () => {
  it("validates real name, ambiguity, empty and exact-NIT responses without exposing base identifiers", () => {
    const payloads = JSON.parse(execFileSync(`${root}/.venv/bin/python`, ["-c", `
import json
from pathlib import Path
from ops.runtime.company_directory import CompanyDirectory
r=CompanyDirectory(Path("artifacts/company-directory-20260908"))
pages=[r.discover(q,20) for q in ("DISTRACOM","RAPPI","NEQUI")]
candidate=r.lookup_candidate(pages[0]["candidates"][0]["candidate_id"])
pages.append(r.discover(candidate["nit_base"],20))
print(json.dumps(pages))
`], { cwd: root, encoding: "utf8", timeout: 30_000, maxBuffer: 2 * 1024 * 1024 }));
    const pages = payloads.map((payload: unknown) => companyDiscoverySchema.parse(payload));
    expect(pages[0].candidates.length).toBeGreaterThan(0);
    expect(pages[1].ambiguous).toBe(true);
    expect(pages[2].candidates).toHaveLength(0);
    expect(pages[3].kind).toBe("nit");
    for (const page of pages) {
      expect(page.coverage.all_companies).toBe(false);
      expect(page.auto_merge).toBe(false);
      for (const candidate of page.candidates) {
        expect(candidate).not.toHaveProperty("nit_base");
        expect(candidate.identity_status).toBe("source_observation_not_canonical");
      }
    }
    expect(companyDiscoverySchema.safeParse({ ...payloads[0], auto_merge: true }).success).toBe(false);
    const coverage = pages[0].coverage.per_source;
    expect(coverage.some(source => source.source_id === "www.datos.gov.co:c82u-588k" && source.status === "not_loaded")).toBe(true);
    const html = renderToStaticMarkup(createElement(CompanyDiscoveryCoverage, { result: pages[0] }));
    expect(html).toContain("No cargada · no participa en resultados");
    expect(html).toContain("No es un registro completo de todas las empresas");
    expect(html).not.toContain("2.464");

    // Isolated declaration-shape controls, not fabricated RUES source acceptance.
    const candidate = pages[0].candidates[0];
    expect(companyCheckDigitLabel(candidate)).toContain("no declarado");
    expect(companyCandidateSchema.safeParse({ ...candidate, check_digit_status: "source_declared_checksum_valid" }).success).toBe(false);
    const declaredShape = companyCandidateSchema.parse({ ...candidate, check_digit: "1", check_digit_status: "source_declared_checksum_valid", source_years: [] });
    expect(companyCheckDigitLabel(declaredShape)).toContain("no verificación RUT");
    expect(declaredShape.source_years).toEqual([]);
    expect(companyDiscoverySchema.safeParse({ ...payloads[0], coverage: { ...payloads[0].coverage, per_source: undefined, scope: "retained_corporate_source_observations" } }).success).toBe(false);
    expect(companyDiscoverySchema.safeParse({ ...payloads[0], coverage: { ...payloads[0].coverage, per_source: coverage.map(source => ({ ...source, status: "not_loaded" })) } }).success).toBe(false);
    const filteredShape = companyDiscoverySchema.parse({ ...payloads[0], coverage: { ...payloads[0].coverage, publication_scan_complete: false, per_source: coverage.map(source => source.status === "loaded" ? { ...source, publication_scan_complete: false, filtered_scan_complete: true } : source) } });
    const filteredHtml = renderToStaticMarkup(createElement(CompanyDiscoveryCoverage, { result: filteredShape }));
    expect(filteredHtml).toContain("Filtro aprobado leído completo; no toda la publicación");
    expect(filteredHtml).toContain("no incluye la totalidad de las publicaciones");
  });
});
