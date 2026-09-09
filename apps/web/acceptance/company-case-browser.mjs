/** Actual browser -> Node BFF -> isolated HTTP P20/P05 SQLite acceptance.
 * Existing live source cache only; no production mutations or browser route mocks.
 * Node transport remapping is test-local, not a production auth/network bypass.
 */
import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { createCpdiWebServer } from "../server.mjs";

const backend = new URL(process.env.CPDI_ACCEPTANCE_API);
assert.equal(backend.hostname, "127.0.0.1");
const credential = process.env.CPDI_ACCEPTANCE_ANALYST;
assert(credential && process.env.CPDI_PUBLIC_READ_BEARER);
assert.notEqual(credential, process.env.CPDI_PUBLIC_READ_BEARER);
const output = resolve(process.env.CPDI_ACCEPTANCE_OUTPUT);
await mkdir(output, { recursive: true });
process.env.CPDI_UPSTREAM_API_BASE_URL = "http://api.cpdi.svc.cluster.local:8000";
process.env.CPDI_ALLOW_CLUSTER_HTTP_UPSTREAM = "true";
const actualFetch = globalThis.fetch;
const receipts = [];
globalThis.fetch = async (input, options) => {
  const url = new URL(input);
  assert.equal(url.origin, "http://api.cpdi.svc.cluster.local:8000", "Unexpected outgoing transport");
  const response = await actualFetch(new URL(url.pathname + url.search, backend), options);
  receipts.push({ path: url.pathname, method: options.method, status: response.status });
  return response;
};
const { chromium } = await import(pathToFileURL(resolve(process.env.CPDI_PLAYWRIGHT_MODULE)).href);
const server = createCpdiWebServer();
await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
const origin = `http://127.0.0.1:${server.address().port}`;
let browser;
try {
  browser = await chromium.launch({ headless: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
  page.setDefaultTimeout(12_000);
  const errors = [], external = [];
  page.on("pageerror", error => errors.push(error.name));
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin !== origin) { external.push("unexpected_external_origin"); return route.abort(); }
    return route.continue();
  });
  await page.goto(`${origin}/investigations`, { waitUntil: "networkidle" });
  await page.getByRole("tab", { name: "Empresa y screening", exact: true }).click();
  await page.getByLabel("Empresa o NIT base", { exact: true }).fill("DISTRACOM");
  await page.getByRole("button", { name: "Consultar Supersociedades", exact: true }).click();
  await page.getByText("4 observaciones fuente", { exact: true }).waitFor();
  await page.getByLabel("Seleccionar nombre publicado", { exact: true }).selectOption({ index: 1 });
  await page.getByRole("button", { name: "Consultar OFAC y ONU", exact: true }).click();
  await page.getByRole("region", { name: "OFAC · SDN", exact: true }).getByText("Sin candidato de nombre en el alcance consultado", { exact: true }).waitFor();
  await page.getByRole("region", { name: "Consejo de Seguridad de la ONU", exact: true }).waitFor();
  await page.getByLabel("Credencial de analista", { exact: true }).fill(credential);
  await page.getByRole("button", { name: "Abrir mi espacio privado", exact: true }).click();
  await page.getByRole("button", { name: "Usar consulta como borrador", exact: true }).click();
  await page.getByLabel("Título del caso", { exact: true }).fill("Acceptance organization source review");
  await page.getByRole("button", { name: "Guardar caso y verificar", exact: true }).click();
  await page.getByText("Caso y nota guardados; lectura posterior verificada.", { exact: true }).waitFor();
  await page.screenshot({ path: resolve(output, "company-case-desktop.png"), fullPage: true });
  assert(!(await page.evaluate(() => JSON.stringify(localStorage) + JSON.stringify(sessionStorage))).includes(credential));
  await page.reload({ waitUntil: "networkidle" });
  await page.getByRole("tab", { name: "Mis casos", exact: true }).click();
  assert.equal(await page.getByLabel("Credencial de analista", { exact: true }).inputValue(), "");
  await page.getByLabel("Credencial de analista", { exact: true }).fill(credential);
  await page.getByRole("button", { name: "Abrir mi espacio privado", exact: true }).click();
  await page.getByRole("button", { name: "Acceptance organization source review · open", exact: true }).click();
  await page.getByRole("heading", { name: "Acceptance organization source review", exact: true }).waitFor();
  await page.locator("summary").filter({ hasText: "Nota ·" }).click();
  const savedContent = JSON.parse(await page.locator("pre").innerText());
  assert.equal(savedContent.source_identity_confirmed, false);
  assert.equal(savedContent.observations.length, 4);
  assert.equal(receipts.filter(r => r.path === "/v1/cases" && r.method === "POST" && r.status === 201).length, 1);
  assert.equal(receipts.filter(r => r.path.endsWith("/notes") && r.method === "POST" && r.status === 201).length, 1);
  await page.setViewportSize({ width: 390, height: 844 });
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "Mobile overflow");
  await page.screenshot({ path: resolve(output, "case-reopened-mobile.png"), fullPage: true });
  await page.goto(`${origin}/sources`, { waitUntil: "networkidle" });
  await page.getByRole("heading", { name: "Conexiones y ontología", exact: true }).waitFor();
  await page.getByLabel("Filtrar inventario ontológico", { exact: true }).fill("3mr9-57sy");
  await page.getByRole("button", { name: "Filtrar", exact: true }).click();
  await page.getByText("www.datos.gov.co:3mr9-57sy", { exact: true }).waitFor();
  await page.screenshot({ path: resolve(output, "ontology-mobile.png"), fullPage: true });
  assert.deepEqual(errors, []); assert.deepEqual(external, []);
  await writeFile(resolve(output, "receipt.json"), JSON.stringify({ scope: "isolated_http_bff_sqlite_browser_with_live_source_cache", production_deployed: false, checks: ["lookup_four_live_observations", "ofac_bounded_no_candidate_not_clearance", "distinct_public_viewer_and_private_analyst", "create_note_readback", "reload_reauthenticate_reopen", "no_persistent_browser_credentials", "ontology_unprofiled_id", "mobile_case_no_overflow", "no_page_errors", "no_external_browser_requests"], receipts }, null, 2) + "\n");
  console.log("COMPANY_CASE_BROWSER_PASS");
} finally {
  await browser?.close(); globalThis.fetch = actualFetch;
  server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
}
