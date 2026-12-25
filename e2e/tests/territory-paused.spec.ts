/** When operators close the figures of the DANE, no page about a place shows them, and each one says why. */
import { expect, type Page } from "@playwright/test";
import { folder, open } from "../support/program.js";
import { button, link, look, main, said, test, title } from "./territory.js";

const REASON = "La población quedó en miles en la última edición.";

/** Closes a group of sources for everybody, as whoever runs Traza does. */
async function pause(page: Page, origin: string, group: string, message: string) {
  await page.goto(`${origin}/source-operations/${group}/pausar`);
  await page.getByRole("textbox", { name: "Por qué" }).fill(REASON);
  await page.getByLabel("Qué leerá quien la necesite").fill(message);
  await button(page, "Poner en pausa para todos").click();
  await said(page, "La fuente quedó en pausa");
}

test("una fuente en pausa no muestra sus cifras en ninguna página de un lugar", async ({ browser }) => {
  const home = await folder();
  const traza = await open(home.path, ["demo"]);
  try {
    // The spec runs on a program of its own, because closing a source closes it for everybody.
    const page = await (await browser.newContext({ baseURL: traza.origin })).newPage();
    const places = "Los perfiles vuelven el lunes. Mientras tanto usa el portal del DANE.";
    await page.goto("/markets/05001");
    await expect(main(page)).toContainText("Tamaño de la economía");
    await pause(page, traza.origin, "dane_profiles", places);

    for (const [address, gone] of [
      ["/markets/05001", "Tamaño de la economía"],
      ["/markets/05", "Sus municipios"],
      ["/markets/colombia", "Trabajo y precios"],
      ["/markets/comparar?lugar=05&lugar=17", "La diferencia es"],
      ["/markets/guardar?lugar=05", "Qué guardar de cada lugar"],
      ["/markets", "Puesto"],
    ]) {
      await page.goto(address!);
      await expect(main(page), address).toContainText(places);
      await expect(main(page), address).not.toContainText(gone!);
    }
    // Finding a place and everything that comes from somewhere else goes on.
    await page.getByLabel("Departamento o municipio").fill("Medellín");
    await link(main(page), /^Medellín/).first().click();
    await expect(title(page, "Medellín")).toBeVisible();
    await expect(main(page).getByRole("heading", { name: "Las cifras del DANE están en pausa" })).toBeVisible();
    await expect(link(main(page), "Guardar en un caso")).toHaveCount(0);
    await look(page);
    await page.goto("/markets/consumo?familia=ECV");
    await expect(main(page)).toContainText("preguntas con cifras");

    const surveys = "Las encuestas vuelven en una semana.";
    await pause(page, traza.origin, "survey_reads", surveys);
    for (const address of ["/markets/consumo", "/markets/encuestas"]) {
      const reply = await page.goto(address);
      expect(reply?.status(), address).toBe(503);
      await expect(main(page), address).toContainText(surveys);
    }
  } finally {
    await traza.stop();
    await home.remove();
  }
});
