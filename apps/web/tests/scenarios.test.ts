// Deliberately isolated mathematical vectors, never production customer/source data.
import { expect, it } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import vectors from "./scenarios.fixture.json";
import { ScenarioResultView, ScenarioWorkspace } from "../src/components/ScenarioWorkspace";
import { canonicalScenarioRequest, scenarioFromForm, scenarioRequestSchema, validateScenarioResult } from "../src/scenarios";

for (const [name, value] of Object.entries(vectors)) it(`validates the Python ${name} formula result and canonical hash`, async () => {
  const result = await validateScenarioResult(value, scenarioRequestSchema.parse(value.request));
  expect(result.sha256).toEqual(value.sha256);
  const markup = renderToStaticMarkup(createElement(ScenarioResultView, { result }));
  expect(markup).toContain(value.result);
  expect(markup).toContain("no es demanda observada");
  expect(markup).toContain("Supuesto del cliente");
  expect(markup).toContain("Isolated test assumption record");
});

it("rejects tampered and differently scoped results", async () => {
  await expect(validateScenarioResult({ ...vectors.paint, result: "999" })).rejects.toThrow("INTEGRITY");
  const request = scenarioRequestSchema.parse(vectors.paint.request);
  request.scope.question = "Another question";
  await expect(validateScenarioResult(vectors.paint, request)).rejects.toThrow("SCOPE");
});

it("canonicalizes decimal trailing zeros without binary floating-point arithmetic", async () => {
  const request = scenarioRequestSchema.parse(vectors.paint.request);
  request.inputs.area!.value = "100.0000";
  request.inputs.waste!.value = "0.10000";
  expect(canonicalScenarioRequest(request).inputs.area!.value).toBe("100");
  await expect(validateScenarioResult(vectors.paint, request)).resolves.toBeDefined();
});

function paintForm(): FormData {
  const data = new FormData(); const request = vectors.paint.request;
  data.set("title", request.title);
  for (const [key, value] of Object.entries(request.scope)) data.set(key, value);
  data.set("area_basis", request.area_basis); data.set("area_eligibility", request.area_eligibility);
  for (const [key, input] of Object.entries(request.inputs)) for (const [name, value] of Object.entries(input)) if (value !== null) data.set(`${key}.${name}`, value);
  for (const sensitivity of request.sensitivity) { data.set(`${sensitivity.input_key}.low`, sensitivity.low); data.set(`${sensitivity.input_key}.high`, sensitivity.high); }
  return data;
}

it("collects the exact typed form and never converts a blank value to zero", () => {
  const form = paintForm();
  expect(scenarioFromForm(form, "paint", [])).toEqual(vectors.paint.request);
  form.set("area.value", ""); expect(() => scenarioFromForm(form, "paint", [])).toThrow();
  form.set("area.value", "NaN"); expect(() => scenarioFromForm(form, "paint", [])).toThrow();
  form.set("area.value", "Infinity"); expect(() => scenarioFromForm(form, "paint", [])).toThrow();
  form.set("area.value", "100"); form.set("coverage.high", ""); expect(() => scenarioFromForm(form, "paint", [])).toThrow();
});

it("starts with blank business inputs and shows the household statistical gate", () => {
  const markup = renderToStaticMarkup(createElement(ScenarioWorkspace, { calculate: async () => { throw new Error("Must not calculate while rendering"); } }));
  expect(markup).toContain("Sin escenario calculado");
  expect(markup).toContain("gasto de hogares permanece deshabilitada");
  expect(markup).not.toMatch(/name="area\.value"[^>]*value="\d/);
  expect(markup).not.toContain("Escenario guardado");
});
