/** Isolated browser replay: no production credentials, upstream requests or deployments.
 * Uses Playwright's documented route mocks and download-event verification.
 * Input is an explicitly exported, validated public aggregate cache snapshot.
 */
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { createCpdiWebServer } from "../server.mjs";

const { values } = parseArgs({ options: { input: { type: "string" }, output: { type: "string" }, "playwright-module": { type: "string" } } });
assert(values.input && values.output, "Explicit --input and --output required");
const inputBody = await readFile(resolve(values.input));
const input = JSON.parse(inputBody);
assert.equal(input.scope, "controlled_browser_replay_not_live_http");
const output = resolve(values.output);
await mkdir(output, { recursive: true });
const { chromium } = await import(values["playwright-module"] ? pathToFileURL(resolve(values["playwright-module"])).href : "playwright");
const server = createCpdiWebServer();
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
try {
  browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  const errors = [], requests = [], external = [];
  let mode = "normal", unblock, cancelStarted;
  page.on("pageerror", error => errors.push(error.name));
  await page.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) { external.push(url.origin); return route.abort(); }
    if (url.pathname !== "/api/cpdi-public") return route.continue();
    assert.equal(route.request().method(), "GET");
    const path = url.searchParams.get("path");
    if (path === "/health/ready") return route.fulfill({ json: { ready: true, release_id: "controlled-browser-replay" } });
    if (path === "/v1/decisions") return route.fulfill({ json: input.catalog });
    const recipe = path?.replace("/v1/decisions/", "");
    requests.push({ recipe, department: url.searchParams.get("department"), year: url.searchParams.get("year") });
    if (mode === "cancel") {
      cancelStarted?.();
      await new Promise(resolve => { unblock = resolve; });
      return route.abort().catch(() => {});
    }
    if (mode === "busy") return route.fulfill({ status: 429, json: { error: { safe_message: "Synthetic busy-source scenario", code: "DECISION_FILL_BUSY" } } });
    if (mode === "partial" && recipe === "procurement-methods" && url.searchParams.get("department") === "08") return route.fulfill({ status: 503, json: { error: { safe_message: "Synthetic missing-source scenario", code: "DECISION_SOURCE_UNAVAILABLE" } } });
    const result = input.results.find(item => item.recipe.recipe_id === recipe && item.department.code === url.searchParams.get("department") && String(item.year) === url.searchParams.get("year"));
    assert(result, "Replay has no exact scope response");
    return route.fulfill({ json: result });
  });
  const ready = async () => {
    await page.goto(`${origin}/investigations?q=software`, { waitUntil: "networkidle" });
    await page.getByRole("button", { name: "Consultar y preparar informe", exact: true }).waitFor();
    assert.equal(await page.getByRole("tab", { name: "Resolver una decisión", exact: true }).getAttribute("aria-selected"), "true");
  };
  const run = () => page.getByRole("button", { name: "Consultar y preparar informe", exact: true }).click();
  const download = async filename => {
    const pending = page.waitForEvent("download");
    await page.getByRole("button", { name: "Exportar informe y evidencia", exact: true }).click();
    const file = await pending;
    await file.saveAs(resolve(output, filename));
    return JSON.parse(await readFile(resolve(output, filename), "utf8"));
  };
  await ready();
  assert.equal(requests.length, 0, "Do not execute sources or catalog discovery before user action");
  await run();
  await page.getByText(/4\/4 lecturas finalizadas/).waitFor();
  await page.getByRole("img", { name: /Comparación territorial/ }).first().locator("svg").waitFor();
  const report = await download("purchasing-brief.json");
  assert.equal(report.contract, "cpdi-decision-brief/1");
  assert.equal(report.outcomes.length, 4);
  assert(report.outcomes.every(item => item.status === "succeeded"));
  assert.equal(report.comparisons.length, 2);
  assert(report.observations.every(item => item.source_evidence.length));
  for (const outcome of report.outcomes) {
    const original = input.results.find(item => item.run_id === outcome.result.run_id);
    assert.deepEqual(outcome.result.evidence, original.evidence);
  }
  await page.screenshot({ path: resolve(output, "desktop.png") });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo(0, 0));
  const viewport = await page.evaluate(() => ({ width: innerWidth, content: document.documentElement.scrollWidth }));
  await page.screenshot({ path: resolve(output, "mobile.png") });
  assert(viewport.content <= viewport.width + 1, `Mobile page overflow: ${JSON.stringify(viewport)}`);
  await page.getByRole("button", { name: "Descartar informe temporal", exact: true }).click();
  assert.equal(await page.getByRole("button", { name: "Exportar informe y evidencia", exact: true }).count(), 0);

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByLabel("Qué necesitas evaluar", { exact: true }).selectOption("agricultural-supply");
  await page.getByLabel("Comparador opcional", { exact: true }).selectOption("");
  await run(); await page.getByText(/1\/1 lecturas finalizadas/).waitFor();
  const agriculture = await download("agriculture-brief.json");
  assert.equal(agriculture.outcomes.length, 1);
  assert(agriculture.observations.length > 0 && agriculture.observations.every(item => item.metric === "production_tonnes"));
  await page.getByLabel("Qué necesitas evaluar", { exact: true }).selectOption("tourism-landscape");
  await run(); await page.getByText(/1\/1 lecturas finalizadas/).waitFor();
  const tourism = await download("tourism-brief.json");
  assert(tourism.observations.length > 0 && tourism.observations.every(item => item.change_percent === null && item.prior_value === null));

  await page.setViewportSize({ width: 1440, height: 1000 });
  mode = "partial"; requests.length = 0;
  await ready(); await run(); await page.getByText(/4\/4 lecturas finalizadas/).waitFor();
  const partial = await download("partial-brief.json");
  assert.equal(partial.status, "partial");
  assert.equal(partial.outcomes.filter(item => item.status === "succeeded").length, 3);
  assert.equal(partial.comparisons.length, 1);

  mode = "busy"; requests.length = 0;
  await ready(); await run(); await page.getByText("Sin resultado disponible", { exact: true }).waitFor();
  const busy = await download("busy-brief.json");
  assert.equal(requests.length, 1); assert.equal(busy.outcomes.filter(item => item.status === "not_attempted").length, 3);

  mode = "cancel"; requests.length = 0;
  await ready();
  const started = new Promise(resolve => { cancelStarted = resolve; });
  await run(); await started;
  await page.getByRole("button", { name: "Cancelar siguientes lecturas", exact: true }).click();
  await page.getByText("Ejecución cancelada", { exact: true }).waitFor();
  unblock?.();
  assert.equal(requests.length, 1);
  assert.deepEqual(errors, []); assert.deepEqual(external, []);
  const receipt = {
    checked_at: new Date().toISOString(), scope: "isolated_browser_replay_not_deployed_acceptance", status: "pass",
    input_sha256: createHash("sha256").update(inputBody).digest("hex"),
    report_sha256: createHash("sha256").update(await readFile(resolve(output, "purchasing-brief.json"))).digest("hex"),
    report_outcomes: report.outcomes.length, report_observations: report.observations.length,
    scenarios: ["explicit_execution", "four_read_brief", "rendered_comparison_charts", "download_evidence_matches", "mobile_no_overflow", "discard", "agricultural_single_department", "tourism_no_cohort_growth", "one_source_failure", "busy_stops_queue", "cancellation_stops_queue"],
    javascript_errors: errors.length, external_requests: external.length,
    network_sources_replayed: true, live_api_authentication_tested: false, deployed: false,
  };
  await writeFile(resolve(output, "browser-receipt.json"), JSON.stringify(receipt, null, 2) + "\n");
  console.log(JSON.stringify(receipt));
} finally {
  await browser?.close();
  await new Promise(resolve => server.close(resolve));
}
