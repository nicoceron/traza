import { describe, expect, it } from "vitest";
import {
  companyCoverageCards,
  counterpartyId,
  counterpartyName,
  errorKind,
  financialYearRows,
  formatNumber,
  latestFactValue,
  metricDomain,
  numericChangePercent,
  relationshipSummary,
  shortId,
  statusFromRows,
} from "../src/ui-model";

describe("analyst UI model", () => {
  it("formats values without inventing missing values", () => {
    expect(formatNumber(1234567.89)).toBe("1.234.567,89");
    expect(formatNumber(null)).toBe("—");
    expect(formatNumber("not-a-number")).toBe("not-a-number");
  });

  it("maps decision domains from metric vocabulary", () => {
    expect(metricDomain("PIB departamental")).toBe("GDP / activity");
    expect(metricDomain("GEIH unemployment rate")).toBe("Labor");
    expect(metricDomain("SIPSA wholesale prices")).toBe("SIPSA");
    expect(metricDomain("BanRep inflation")).toBe("BanRep macro");
    expect(metricDomain("DIAN exports")).toBe("DIAN trade");
  });

  it("preserves provisional, suppressed and empty states", () => {
    expect(statusFromRows([])).toBe("empty");
    expect(statusFromRows([{ status: "preliminary", value: 2 }])).toBe("provisional");
    expect(statusFromRows([{ status: "suppressed", value: null }])).toBe("suppressed");
    expect(errorKind(503)).toBe("degraded");
  });

  it("keeps company source coverage domain-specific", () => {
    const cards = companyCoverageCards(
      ["ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a"],
      [{ fact_type: "source_role", value: "procurement_provider_registry" }],
      [],
    );
    expect(cards.map(({ title, status }) => ({ title, status }))).toEqual([
      { title: "Finanzas · Supersociedades", status: "Sin observaciones" },
      { title: "Identidad · SECOP", status: "Identidad observada" },
      { title: "Contratación · SECOP", status: "Sin observaciones en la ventana" },
      { title: "Sanciones y listas oficiales", status: "Consulta independiente" },
    ]);
  });

  it("builds chronological financial rows from dated facts", () => {
    const facts = [
      { fact_id: "revenue-2024", fact_type: "operating_revenue", value: 150, valid_from: "2024-01-01", assertion_type: "SOURCE", evidence: [] },
      { fact_id: "assets-2023", fact_type: "total_assets", value: 80, valid_from: "2023-01-01", assertion_type: "SOURCE", evidence: [] },
      { fact_id: "revenue-2023", fact_type: "operating_revenue", value: 100, valid_from: "2023-01-01", assertion_type: "SOURCE", evidence: [] },
    ];
    const rows = financialYearRows(facts);
    expect(rows.map((row) => row.year)).toEqual([2023, 2024]);
    expect(rows[0]?.values.operating_revenue).toBe(100);
    expect(numericChangePercent(rows, "operating_revenue")).toBe(50);
    expect(latestFactValue(facts, "operating_revenue")).toBe(150);
  });

  it("summarizes relationships around the selected subject", () => {
    const relationships = [
      { relationship_id: "rel-1", relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY", source_entity_id: "company", target_entity_id: "buyer-1", source_entity_name: "Company", target_entity_name: "Buyer One", valid_from: "2024-01-10", valid_to: "2024-12-31", review_status: "source_asserted", evidence: [] },
      { relationship_id: "rel-2", relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY", source_entity_id: "buyer-2", target_entity_id: "company", source_entity_name: "Buyer Two", target_entity_name: "Company", valid_from: "2023-05-04", valid_to: null, review_status: "source_asserted", evidence: [] },
    ];
    expect(counterpartyId(relationships[0]!, "company")).toBe("buyer-1");
    expect(counterpartyName(relationships[1]!, "company")).toBe("Buyer Two");
    expect(relationshipSummary(relationships, "company")).toEqual({ total: 2, uniqueCounterparties: 2, earliestDate: "2023-05-04", latestDate: "2024-12-31" });
    expect(shortId("entity-0123456789abcdef")).toBe("entity-0…89abcdef");
  });

  it("never treats absent financial values as zero in a change calculation", () => {
    const rows = [{ year: 2022, facts: {}, values: { operating_revenue: 100 } }, { year: 2023, facts: {}, values: { operating_revenue: null } }];
    expect(numericChangePercent(rows, "operating_revenue")).toBeNull();
    expect(numericChangePercent([...rows, { year: 2024, facts: {}, values: { operating_revenue: 150 } }], "operating_revenue")).toBe(50);
  });
});
