import test from "node:test";
import assert from "node:assert/strict";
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
} from "../dist/web/src/ui-model.js";

test("formats numeric values without inventing missing values", () => {
  assert.equal(formatNumber(1234567.89), "1,234,567.89");
  assert.equal(formatNumber(null), "—");
  assert.equal(formatNumber("not-a-number"), "not-a-number");
});

test("maps decision domains from metric vocabulary", () => {
  assert.equal(metricDomain("PIB departamental"), "GDP / activity");
  assert.equal(metricDomain("GEIH unemployment rate"), "Labor");
  assert.equal(metricDomain("SIPSA wholesale prices"), "SIPSA");
  assert.equal(metricDomain("BanRep inflation"), "BanRep macro");
  assert.equal(metricDomain("DIAN exports"), "DIAN trade");
  assert.equal(metricDomain("unknown source"), "Other");
});

test("preserves provisional, suppressed and empty result states", () => {
  assert.equal(statusFromRows([]), "empty");
  assert.equal(statusFromRows([{ status: "preliminary", value: 2 }]), "provisional");
  assert.equal(statusFromRows([{ status: "suppressed", value: null }]), "suppressed");
  assert.equal(statusFromRows([{ value: 2 }]), "available");
});

test("classifies typed public API failures for the UI", () => {
  assert.equal(errorKind(401), "auth");
  assert.equal(errorKind(403), "forbidden");
  assert.equal(errorKind(503), "degraded");
  assert.equal(errorKind(422), "failure");
});

test("keeps company source coverage domain-specific", () => {
  const cards = companyCoverageCards(
    ["ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a"],
    [{ fact_type: "source_role", value: "procurement_provider_registry" }],
    [],
  );

  assert.deepEqual(
    cards.map(({ title, status }) => ({ title, status })),
    [
      { title: "Supersoc financial profile", status: "not observed" },
      { title: "SECOP provider identity", status: "identity evidence present" },
      { title: "SECOP contracts / processes", status: "not observed in bounded period" },
      { title: "Sanctions / official lists", status: "not connected" },
    ],
  );
});

test("requires the explicit source contract before showing company evidence", () => {
  const cards = companyCoverageCards(
    ["ast_39ec3b73d3689d6cde9c9bbbaa4a7d5a", "unrelated-evidence"],
    [{ fact_type: "source_role", value: "unrelated_role" }],
    [{ relationship_type: "UNRELATED", evidence: [{}] }],
  );

  assert.equal(cards[0].status, "not observed");
  assert.equal(cards[1].status, "not observed");
  assert.equal(cards[2].status, "not observed in bounded period");
  assert.equal(cards[3].status, "not connected");
});

test("shows financial and procurement evidence only from their exact contracts", () => {
  const cards = companyCoverageCards(
    ["ast_f2a2edd78728dab80274b65d4bea7ccf"],
    [],
    [{ relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY", evidence: [{}] }],
  );

  assert.equal(cards[0].status, "evidence present");
  assert.equal(cards[1].status, "not observed");
  assert.equal(cards[2].status, "relationship evidence present");
});

test("builds chronological financial rows from dated source facts", () => {
  const facts = [
    { fact_id: "revenue-2024", fact_type: "operating_revenue", value: 150, valid_from: "2024-01-01", assertion_type: "SOURCE", evidence: [{}] },
    { fact_id: "assets-2023", fact_type: "total_assets", value: 80, valid_from: "2023-01-01", assertion_type: "SOURCE", evidence: [{}] },
    { fact_id: "revenue-2023", fact_type: "operating_revenue", value: 100, valid_from: "2023-01-01", assertion_type: "SOURCE", evidence: [{}] },
    { fact_id: "ignored", fact_type: "domicile_city", value: "Bogotá", valid_from: "2024-01-01", assertion_type: "SOURCE", evidence: [{}] },
  ];

  const rows = financialYearRows(facts);

  assert.deepEqual(rows.map((row) => row.year), [2023, 2024]);
  assert.equal(rows[0].values.operating_revenue, 100);
  assert.equal(rows[0].values.total_assets, 80);
  assert.equal(rows[1].facts.operating_revenue.fact_id, "revenue-2024");
  assert.equal(numericChangePercent(rows, "operating_revenue"), 50);
  assert.equal(numericChangePercent(rows, "profit_loss"), null);
  assert.equal(latestFactValue(facts, "operating_revenue"), 150);
});

test("summarizes relationship evidence around the selected subject", () => {
  const relationships = [
    {
      relationship_id: "rel-1",
      relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY",
      source_entity_id: "company",
      target_entity_id: "buyer-1",
      source_entity_name: "Selected Company",
      target_entity_name: "Buyer One",
      valid_from: "2024-01-10",
      valid_to: "2024-12-31",
      review_status: "source_asserted",
      evidence: [{}],
    },
    {
      relationship_id: "rel-2",
      relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY",
      source_entity_id: "buyer-2",
      target_entity_id: "company",
      source_entity_name: "Buyer Two",
      target_entity_name: "Selected Company",
      valid_from: "2023-05-04",
      valid_to: null,
      review_status: "source_asserted",
      evidence: [{}],
    },
    {
      relationship_id: "rel-3",
      relationship_type: "SOURCE_PROCUREMENT_COUNTERPARTY",
      source_entity_id: "company",
      target_entity_id: "buyer-1",
      valid_from: "2025-02-01",
      valid_to: null,
      review_status: "source_asserted",
      evidence: [{}],
    },
  ];

  assert.equal(counterpartyId(relationships[0], "company"), "buyer-1");
  assert.equal(counterpartyId(relationships[1], "company"), "buyer-2");
  assert.equal(counterpartyName(relationships[0], "company"), "Buyer One");
  assert.equal(counterpartyName(relationships[1], "company"), "Buyer Two");
  assert.deepEqual(relationshipSummary(relationships, "company"), {
    total: 3,
    uniqueCounterparties: 2,
    earliestDate: "2023-05-04",
    latestDate: "2025-02-01",
  });
});

test("shortens internal IDs without changing short values", () => {
  assert.equal(shortId("short-id"), "short-id");
  assert.equal(shortId("entity-0123456789abcdef"), "entity-0…89abcdef");
});
