// Only the isolated release stack on the loopback forward. Real SECOP reads.
import { chromium } from "playwright";
import assert from "node:assert/strict";
const browser = await chromium.launch();
try {
  const visits = await Promise.all(
    [
      "equipos de diagnóstico",
      "impresoras multifuncionales",
      "equipo de oficina",
      "vigilancia privada",
      "servicio de mantenimiento",
      "reparación de equipos",
    ].map(async (term) => {
      const page = await browser.newPage();
      await page.goto("http://127.0.0.1:31743/consulta.html");
      await page.getByLabel("Año explícito").selectOption("2025");
      await page.getByLabel("Etapa de la fuente").selectOption("plans");
      await page.getByLabel("Frase pública").fill(term);
      const visit = { page, term };
      page.on("response", (response) => {
        if (
          new URL(response.url()).searchParams.get("path") === "/v1/buyer-discovery" &&
          response.request().headers()["x-traza-cancel"] !== "1" &&
          response.status() === 200
        ) {
          visit.response = response;
        }
      });
      return visit;
    }),
  );
  const slots = await Promise.all(
    visits.map(async (visit) => {
      const { page } = visit;
      const initial = page.waitForResponse(
        (r) => new URL(r.url()).searchParams.get("path") === "/v1/buyer-discovery",
        { timeout: 65000 },
      );
      await page.getByRole("button", { name: "Consultar fuente pública" }).click();
      return Object.assign(visit, { initial });
    }),
  );
  const queued = await Promise.any(
    slots.map(async (slot) => {
      const response = await slot.initial;
      assert.equal(response.status(), 202);
      assert((await response.json()).ahead >= 3);
      return slot;
    }),
  );
  const { page } = queued;
  await page.getByRole("button", { name: "Ver el índice sin perder mi turno" }).click();
  await page.locator(".buyer-preview").waitFor();
  assert(await page.getByRole("button", { name: "Cancelar búsqueda" }).isVisible());
  const other = await Promise.any(
    slots
      .filter((s) => s !== queued)
      .map(async (slot) => {
        const response = await slot.initial;
        assert.equal(response.status(), 202);
        assert((await response.json()).ahead >= 3);
        return slot.page;
      }),
  );
  const cancel = other.waitForResponse((r) => r.request().headers()["x-traza-cancel"] === "1");
  await other.getByRole("button", { name: "Cancelar búsqueda" }).click();
  assert.equal((await cancel).status(), 200);
  assert(await other.getByRole("button", { name: "Consultar fuente pública" }).isEnabled());
  for (const visit of slots) {
    if (visit.page === other) continue;
    await visit.page.locator(".buyer-results").waitFor({ timeout: 180000 });
    assert.equal(await visit.page.locator(".buyer-preview").count(), 0);
    const { snapshot } = await visit.response.json();
    assert.equal(snapshot.scope.term, visit.term);
    assert.equal(await visit.page.locator(".buyer-list li").count(), snapshot.rows.length);
    const title = await visit.page.locator(".buyer-results h2").innerText();
    if (snapshot.rows.length) assert(title.includes(visit.term));
    else assert.equal(title, "Sin observaciones para este alcance");
  }
  console.log("Five live UI results, one cancelled ticket and one interim preview verified");
} finally {
  await browser.close();
}
