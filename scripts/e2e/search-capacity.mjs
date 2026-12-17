// Opt in against a clean local runtime only. Each form submission reads real SECOP data.
import assert from "node:assert/strict";
import { chromium } from "playwright";

const port = Number(process.env.TRAZA_WEB_PORT);
assert(Number.isInteger(port) && port > 0 && port < 65536);
const terms = `computadores impresoras escaner mobiliario escritorios sillas mesas armarios
archivadores ventiladores teclados televisores monitores proyectores tabletas servidores
uniformes zapatos botas guantes gafas cascos chalecos chaquetas camisas pantalones
pintura cemento ladrillos madera tuberia ferreteria herramientas maquinaria
vehiculos llantas motocicletas bicicletas repuestos ambulancias camiones
alimentos frutas verduras carnes leche panaderia refrigerios almuerzos desayunos
medicamentos vacunas equipos insumos instrumental reactivos laboratorio
papeleria papel sobres carpetas tinta toner libros cuadernos cartillas
cables baterias bombillos luminarias paneles transformadores generadores
colchones camas cobijas sabanas toallas cortinas persianas
limpieza aseo desinfectante jabon bolsas contenedores canecas
semillas abonos fertilizantes plantas arboles viveros
balones medallas trofeos instrumentos juguetes bicicletas botiquines
extintores radios antenas parlantes amplificadores microfonos sonido
motobombas tanques filtros valvulas herramientas plomeria materiales`;
const browser = await chromium.launch({ channel: "chrome" });
try {
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${port}/customers`, { waitUntil: "networkidle" });
  for (const [label, value] of [
    ["Tipo de oferta", "goods"], ["Canal del comprador", "public_institutions"],
    ["Industria del comprador", "unknown"], ["Etapa de la fuente", "processes"],
    ["Año explícito", "2026"], ["Ubicación del comprador", "national"],
  ]) await page.getByLabel(label).first().selectOption(value);
  let fetched = 0;
  for (const term of new Set(terms.split(/\s+/))) {
    await page.getByLabel("Frase pública").fill(term);
    const pending = page.waitForResponse(
      r => new URL(r.url()).searchParams.get("path") === "/v1/buyer-discovery",
      { timeout: 65000 },
    );
    await page.getByRole("button", { name: /Consultar fuente pública/ }).click();
    const response = await pending;
    const { snapshot, cache_state, error } = await response.json();
    console.log(term, response.status(), cache_state ?? error?.code, error?.details?.cause_code ?? "");
    if (response.status() === 503 && error?.code === "BUYER_SOURCE_UNAVAILABLE") continue;
    assert(response.ok());
    await page.locator(".buyer-results").waitFor();
    assert.equal(await page.locator(".buyer-list li").count(), snapshot.rows.length);
    if (cache_state === "fetched" && ++fetched === 101) break;
    await page.waitForTimeout(1000);
  }
  assert.equal(fetched, 101);
  console.log(fetched, "new public results rendered in one browser session");
} finally {
  await browser.close();
}
