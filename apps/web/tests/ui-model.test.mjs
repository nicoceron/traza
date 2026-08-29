import test from "node:test";
import assert from "node:assert/strict";
import { errorKind, formatNumber, metricDomain, statusFromRows } from "../dist/web/src/ui-model.js";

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
