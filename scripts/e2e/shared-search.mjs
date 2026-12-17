// Run after the public browser journey. Five visitors use the same published search.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser = await chromium.launch({ channel: "chrome" });
const url = "https://traza.nicocerond.workers.dev/customers";
const failures = [];
try {
  const visitors = await Promise.all(
    [375, 414, 820, 1024, 1366].map(async (width) => {
      const p = await browser.newPage({ viewport: { width, height: 850 } });
      p.on("pageerror", (e) => failures.push([width, e.name]));
      p.on("response", (r) => {
        const path = new URL(r.url()).searchParams.get("path");
        if (r.status() === 401 && path === "/v1/auth/session") return;
        if (r.status() >= 400) failures.push([width, path, r.status()]);
      });
      await p.goto(url, { waitUntil: "networkidle", timeout: 120000 });
      for (const [label, value] of [
        ["Tipo de oferta", "goods"],
        ["Canal del comprador", "public_institutions"],
        ["Industria del comprador", "unknown"],
        ["Etapa de la fuente", "processes"],
        ["Año explícito", "2026"],
        ["Ubicación del comprador", "national"],
      ])
        await p.getByLabel(label).first().selectOption(value);
      await p.getByLabel("Frase pública").fill("computadores");
      return { p, width };
    }),
  );
  const records = await Promise.all(
    visitors.map(async ({ p, width }) => {
      const start = Date.now();
      await p.getByRole("button", { name: /Consultar fuente pública/ }).click();
      const rows = p.locator(".buyer-list li");
      await rows.first().waitFor({ timeout: 65000 });
      const elapsed = Date.now() - start;
      assert.equal(await rows.count(), 20);
      assert.equal(
        await p.evaluate(() => document.documentElement.scrollWidth),
        width,
      );
      assert(await p.getByLabel("Especificación PRIVADA").isDisabled());
      const chosen = rows.first().getByRole("checkbox");
      await chosen.check();
      assert.equal(await p.locator(".buyer-list input:checked").count(), 1);
      console.log(width, "px", elapsed, "ms");
      return chosen.getAttribute("aria-label");
    }),
  );
  assert(records[0] && new Set(records).size === 1);
  assert.deepEqual(failures, []);
  console.log("Five independent browser sessions completed the same search");
} finally {
  await browser.close();
}
