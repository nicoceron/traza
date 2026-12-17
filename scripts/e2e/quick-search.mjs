// Exercise the published link, dated previews, live provenance and CSV controls.
import { chromium } from "playwright";
import assert from "node:assert/strict";

const live = process.argv.includes("--live-public");
const origin = live ? "https://traza.nicocerond.workers.dev" : "http://127.0.0.1:31743";
const current = Number(
  new Intl.DateTimeFormat("es-CO", { timeZone: "America/Bogota", year: "numeric" }).format(new Date()),
);
const browser = await chromium.launch();
const errors = [];
const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
page.on("pageerror", (error) => errors.push(error.name));
const responseFor = (path) =>
  page.waitForResponse((r) => new URL(r.url()).searchParams.get("path") === path && r.status() !== 202, {
    timeout: 150_000,
  });
try {
  await page.goto(origin + "/customers", { waitUntil: "domcontentloaded" });
  await page.getByRole("link", { name: /Buscar en el índice nacional/ }).click();
  await page.getByRole("heading", { name: "Consulta rápida de SECOP II" }).waitFor();
  assert.equal(new URL(page.url()).origin, origin);
  console.log("Loaded", page.url());
  const year = page.getByLabel("Año explícito");
  const stage = page.getByLabel("Etapa de la fuente");
  const input = page.getByLabel("Frase pública");
  const index = page.getByRole("button", { name: "Buscar en el índice" });
  const source = page.getByRole("button", { name: "Consultar fuente pública" });
  await year.selectOption("2022");
  assert((await index.isDisabled()) && (await source.isEnabled()));
  await input.fill("mantenimiento");
  for (const y of [current - 1, current]) {
    await year.selectOption(String(y));
    for (const [kind, dataset] of Object.entries({
      plans: "9sue-ezhx",
      processes: "p6dx-8zbt",
      contracts: "jbjy-vk9h",
    })) {
      await stage.selectOption(kind);
      const ready = responseFor("/v1/buyer-preview");
      const t = Date.now();
      await index.click();
      const response = await ready;
      assert.equal(response.status(), 200, kind + " " + y);
      assert.match(response.headers()["cache-control"] || "", /no-store/);
      const data = await response.json();
      assert.equal(data.year, y);
      assert.equal(data.dataset, dataset);
      assert(data.rows.length > 0 && data.rows.length <= 10);
      await page.getByText(/Índice verificado el/).waitFor();
      const rows = await page.locator(".buyer-preview li").allTextContents();
      assert.equal(rows.length, data.rows.length);
      assert(
        rows.every(
          (value, i) =>
            value.includes(data.rows[i].buyer) && value.toLowerCase().includes("mantenimiento"),
        ),
      );
      assert.equal(
        await page.getByRole("link", { name: "Abrir conjunto oficial" }).getAttribute("href"),
        "https://www.datos.gov.co/d/" + dataset,
      );
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      console.log("Indexed", kind, y, rows.length, Date.now() - t, "ms");
    }
  }
  await input.fill("mantenimiento de ascensores");
  assert.equal(await page.locator(".buyer-preview").count(), 0);
  const ready = responseFor("/v1/buyer-discovery");
  await source.click();
  const response = await ready;
  assert.equal(response.status(), 200);
  const { snapshot, cache_state } = await response.json();
  assert.equal(snapshot.scope.term, "mantenimiento de ascensores");
  assert.equal(snapshot.scope.stage, "contracts");
  assert.equal(snapshot.scope.year, current);
  await page.locator(".buyer-results").waitFor();
  assert.equal(await page.locator(".buyer-list li").count(), snapshot.rows.length);
  assert(snapshot.rows.length);
  await page.getByRole("checkbox").first().check();
  const wait = page.waitForEvent("download");
  await page.getByRole("button", { name: /Descargar CSV · selección \(1\)/ }).click();
  const download = await wait;
  assert.match(download.suggestedFilename(), /\.csv$/i);
  assert.equal(await download.failure(), null);
  console.log("Source and CSV", cache_state, snapshot.rows.length);
  assert.deepEqual(errors, []);
} finally {
  await browser.close();
}
