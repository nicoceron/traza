import test from "node:test";
import assert from "node:assert/strict";
import { companyCoverageCards, errorKind, formatNumber, metricDomain, statusFromRows } from "../dist/web/src/ui-model.js";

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
