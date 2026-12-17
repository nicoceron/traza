import { chromium } from "playwright";
import AxeBuilder from "@axe-core/playwright";
import assert from "node:assert/strict";

const base = process.argv.includes("--live-public")
  ? "https://traza.nicocerond.workers.dev"
  : "http://127.0.0.1:31477";
const browser = await chromium.launch({ channel: "chrome" });
const findings = new Set();
try {
  const context = await browser.newContext();
  const page = await context.newPage();
  for (const width of [1366, 375]) {
    await page.setViewportSize({ width, height: 850 });
    for (const route of [
      "/",
      "/suscripcion",
      "/privacidad",
      "/terminos",
      "/support",
      "/customers",
      "/cases",
      "/team",
      "/suppliers",
      "/screening",
      "/markets",
      "/sources",
      "/search",
    ]) {
      await page.goto(base + route, {
        waitUntil: "networkidle",
        timeout: 120000,
      });
      await page.getByRole("heading", { level: 1 }).first().waitFor();
      if (route === "/") {
        await page.keyboard.press("Tab");
        assert.equal(
          await page.locator(":focus").textContent(),
          "Saltar al contenido",
        );
        await page.keyboard.press("Enter");
        assert(
          await page
            .locator("main")
            .evaluate((m) => document.activeElement === m),
        );
      }
      const result = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      console.log(width, route, result.violations.length);
      for (const issue of result.violations) {
        for (const node of issue.nodes) {
          const detail = [
            issue.id,
            node.target.join(" "),
            node.failureSummary?.split("\n").at(-1).trim(),
          ].join(" ");
          if (!findings.has(detail)) console.log("  ", detail);
          findings.add(detail);
        }
      }
    }
  }
} finally {
  await browser.close();
}
assert.equal(findings.size, 0);
