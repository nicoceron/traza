/** What Traza shows to whoever has not come in, and how an account begins from there. */
import { expect, type Page } from "@playwright/test";
import { readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { COPIES, Portal } from "../support/portal.js";
import { folder } from "../support/program.js";
import { email, follow, hosting, test, traza } from "./access.hosting.js";
import { button, heading, look, note } from "./access.steps.js";
import { answer, search, title } from "./market.js";
import { download } from "./reports.js";

const portal = new Portal();
const settings: Record<string, string> = {
  TRAZA_OPERATOR: fileURLToPath(new URL("access.operator.toml", import.meta.url)),
};
let files: Awaited<ReturnType<typeof folder>>;
test.beforeAll(async () => {
  await portal.open();
  for (const table of await Portal.samples()) portal.publish(table);
  for (const table of await Portal.whole([...COPIES.pagos, ...COPIES.contratos])) portal.publish(table);
  settings.TRAZA_REROUTE = portal.reroute;
  // Without a plan people see so few rows that every list has more.
  files = await folder();
  const plans = await readFile(new URL("access.plans.toml", import.meta.url), "utf8");
  settings.TRAZA_PLANS = join(files.path, "plans.toml");
  await writeFile(settings.TRAZA_PLANS, plans.replace("rows = 40", "rows = 3"));
});
hosting({ settings, samples: true, mail: true });
test.afterAll(async () => {
  await portal.close();
  await files.remove();
});

const BODY = "/entidades/alcaldia-de-ejemplo-709000201";
const CONTRACT = "/contratos/CO1.PCCNTR.99010009";
const FIELD = "Nombre o NIT de la entidad";
const canonical = (page: Page) => page.locator('link[rel="canonical"]');
const engines = (page: Page) => page.locator('meta[name="robots"]');

test("cualquiera lee cuánto tarda en pagar una entidad", async ({ visitor }) => {
  const ana = await visitor();
  await ana.goto("/");
  await expect(title(ana)).toHaveText("Antes de ofertar, mira cuánto tarda la entidad en pagar");
  const days = ana.locator(".roads li").filter({ hasText: "Alcaldía de Ejemplo" });
  await expect(days).toContainText("La mitad en 51 días, tres de cada cuatro en 64 días");
  await search(ana, FIELD, "ejemplo");
  await expect(title(ana)).toHaveText("Entidades con «ejemplo»");
  await expect(ana.getByRole("region", { name: "Entidades" }).getByRole("row")).toHaveCount(4);
  await expect(ana.getByText("Sin un plan ves las primeras 3.")).toBeVisible();
  await ana.getByRole("link", { name: "Alcaldía de Ejemplo", exact: true }).click();

  await expect(ana).toHaveURL(traza.origin + BODY);
  await expect(ana).toHaveTitle("¿Cuánto tarda en pagar la Alcaldía de Ejemplo? | Traza");
  await expect(answer(ana)).toContainText("51 días");
  await expect(canonical(ana)).toHaveAttribute("href", traza.origin + BODY);
  // Nobody can take these figures for real ones, nor find them with a search engine.
  await expect(note(ana, "Las entidades, las empresas y las cifras de esta página son inventadas.")).toBeVisible();
  await expect(engines(ana)).toHaveAttribute("content", "noindex, follow");
  const { name, bytes } = await download(ana, ana.getByRole("link", { name: "Descargar las primeras 3 en CSV" }));
  expect(name).toContain("-primeras-3-");
  expect(bytes.toString("utf8").trim().split("\n")).toHaveLength(4);
  expect(bytes.toString("utf8")).toContain("Primeras 3 filas de 4. SECOP II, contratos, datos de ejemplo inventados");

  await ana.goto("/entidades");
  await search(ana, FIELD, "999.000.202-6");
  await ana.getByRole("link", { name: "Hospital San Ejemplo ESE" }).click();
  await expect(title(ana)).toHaveText("¿Cuánto tarda en pagar el Hospital San Ejemplo ESE?");
  await search(await opened(ana, "/entidades"), FIELD, "nadie se llama así");
  await expect(heading(ana, "Ninguna entidad se llama así en SECOP II")).toBeVisible();
});

async function opened(page: Page, path: string): Promise<Page> {
  await page.goto(path);
  return page;
}

test("cada entidad tiene una sola dirección", async ({ visitor }) => {
  const { request } = await visitor();
  for (const old of ["/entidades/709000201", "/entidades/como-se-llamaba-antes-709000201"]) {
    const reply = await request.get(old, { maxRedirects: 0 });
    expect([reply.status(), reply.headers().location]).toEqual([301, BODY]);
  }
  for (const none of ["/entidades/alcaldia-de-ejemplo", "/entidades/alguien-709999999"]) {
    const reply = await request.get(none);
    expect(reply.status()).toBe(404);
    expect(await reply.text()).toContain("Ninguna entidad de SECOP II tiene esa dirección.");
  }
});

test("lo que viene con un plan lo dice, y ninguna persona aparece", async ({ visitor }) => {
  const ana = await visitor();
  await ana.goto("/customers/pagos");
  await expect(note(ana, "La comparación viene con un plan")).toBeVisible();
  await expect(ana.getByRole("table")).toHaveCount(0);
  await ana.goto("/customers/709000201/pagos");
  await expect(answer(ana)).toContainText("51 días");
  await expect(note(ana, "Los otros años y cada factura vienen con un plan")).toBeVisible();
  await expect(ana.getByRole("region", { name: "Facturas" })).toHaveCount(0);
  await ana.goto(CONTRACT);
  await expect(note(ana, "Lo que pasó después de la firma viene con un plan")).toBeVisible();
  await expect(ana.locator("#historia, #pagos, #garantias")).toHaveCount(0);
  await expect(engines(ana)).toHaveAttribute("content", "noindex, follow");
  await expect(canonical(ana)).toHaveCount(0);
  await ana.getByRole("navigation", { name: "Ruta" }).getByRole("link", { name: "Alcaldía de Ejemplo" }).click();
  await expect(ana).toHaveURL(traza.origin + BODY);
  await ana.goto("/contratos/CO1.PCCNTR.99010012");
  await expect(title(ana)).toHaveText("Contrato con una persona");
  await expect(ana.locator("body")).not.toContainText("Persona de Muestra");
});

test("lo demás espera detrás de la puerta", async ({ visitor }) => {
  const ana = await visitor();
  for (const path of ["/cases", "/suppliers?q=papeles", "/customers/709000201/pagos/archivo", "/work/siguiendo", "/sources"]) {
    await ana.goto(path);
    await expect(ana).toHaveURL(`${traza.origin}/entrar?volver=${encodeURIComponent(path)}`);
    await expect(note(ana, "Entra para abrir esa página.")).toBeVisible();
  }
  for (const path of ["/v1/cases", "/v1/entities?query=papeles", "/v1/me"]) {
    expect((await ana.request.get(path)).status(), path).toBe(401);
  }
  const followed = await ana.request.post("/work/siguiendo", { form: { tipo: "body", clave: "709000201" }, maxRedirects: 0 });
  expect(followed.headers().location ?? String(followed.status())).toMatch(/^\/entrar|^40[13]$/);
});

test("una cuenta empieza en la página que alguien lee y vuelve a ella", async ({ visitor }) => {
  const ana = await visitor();
  const account = email("ana");
  await ana.goto(BODY);
  await ana.getByRole("link", { name: "Seguir por correo" }).click();
  await expect(heading(ana, "Prueba Traza 14 días")).toBeVisible();
  await ana.getByLabel("Tu correo de trabajo").fill(account);
  await button(ana, "Mandarme un enlace").click();
  await follow(ana, account, "Tu enlace para entrar a Traza", "Entrar a Traza");
  await button(ana, "Entrar").click();
  await ana.getByLabel("Nombre del espacio").fill("Papeles del Llano");
  await ana.getByLabel("Tu nombre").fill("Ana Gómez");
  await ana.getByRole("checkbox").check();
  await button(ana, "Crear el espacio").click();
  await expect(note(ana, "Listo. Tienes 14 días del plan Equipo para probar.")).toBeVisible();
  await expect(ana).toHaveURL(traza.origin + BODY);
  await button(ana, "Seguir").click();
  await expect(note(ana, "Ya lo sigues.")).toBeVisible();
  // The way to everything that Traza knows about the body opens for whoever has a plan.
  await ana.getByRole("link", { name: "Ver todo lo que Traza sabe de esta entidad" }).click();
  await expect(ana).toHaveURL(`${traza.origin}/customers/709000201`);
  await ana.goto("/");
  await expect(ana.getByText("Para quién")).toHaveCount(0);
  await expect(ana.getByRole("combobox", { name: "Buscar en Traza" })).toBeVisible();
});

test("quien abre demasiadas páginas espera un momento", async ({ visitor }) => {
  const [ana, eva] = [await visitor(), await visitor()];
  const open = async () => (await ana.request.get("/entidades/709000201", { maxRedirects: 0 })).status();
  const all: number[] = [];
  while (all.length < 61) all.push(await open());
  expect(all.slice(0, 60).every((status) => status === 301)).toBe(true);
  expect(all[60]).toBe(429);
  await ana.goto(BODY);
  await expect(note(ana, "Abriste muchas páginas. Intenta de nuevo en")).toBeVisible();
  // It counts for each visitor, and what costs nothing to answer goes on.
  await ana.goto("/planes");
  await expect(title(ana)).toBeVisible();
  await eva.goto(BODY);
  await expect(answer(eva)).toContainText("51 días");
});

test("quien responde por el servicio queda escrito con lo que promete", async ({ visitor }) => {
  const ana = await visitor();
  const main = ana.getByRole("main");
  await ana.goto("/seguridad");
  await expect(main).toContainText("Los datos están en un servidor alquilado en Fráncfort, Alemania.");
  await expect(main).toContainText("te lo contamos en menos de 72 horas");
  await expect(main.getByRole("link", { name: "aquí está listo para firmar" })).toHaveAttribute("href", "https://servicios.example/acuerdo.pdf");
  await ana.goto("/terminos");
  await expect(main).toContainText("Traza es un servicio de Servicios de Ejemplo SAS.");
  await ana.goto("/privacidad");
  await expect(main).toContainText("Calle 1 # 2-3, Bogotá D.C., Colombia");
  await expect(main.getByRole("link", { name: "datos@servicios.example" }).first()).toBeVisible();
  await ana.goto("/planes");
  await expect(main.getByRole("link", { name: "escríbenos" })).toHaveAttribute("href", /^mailto:soporte@servicios\.example/);
  const told = await (await ana.request.get("/.well-known/security.txt")).text();
  expect(told).toContain("Contact: mailto:soporte@servicios.example\n");
  expect(told).toContain(`Canonical: ${traza.origin}/.well-known/security.txt\n`);
  for (const path of ["/seguridad", "/terminos", "/privacidad", "/planes"]) {
    await ana.goto(path);
    expect(await main.innerHTML()).not.toMatch(/gmail|cobrify/i);
  }
});

test("las páginas públicas caben en cualquier pantalla y se entienden sin verlas", async ({ visitor }) => {
  const ana = await visitor();
  const paths = [
    "/", "/entidades", "/entidades?q=ejemplo", BODY, "/customers/pagos", CONTRACT, "/planes", "/seguridad", "/metodo",
    "/terminos", "/privacidad", "/entrar?crear=1&volver=%2Fentidades", "/entrar?volver=%2Fcases",
  ];
  for (const path of paths) {
    expect((await ana.goto(path))?.status(), path).toBe(200);
    await look(ana);
  }
  await ana.setViewportSize({ width: 375, height: 812 });
  await ana.goto("/");
  await expect(ana.getByRole("link", { name: "Entrar" })).toBeHidden();
  await ana.getByText("Menú", { exact: true }).click();
  await expect(ana.getByRole("link", { name: "Entrar" }).filter({ visible: true })).toBeVisible();
  await ana.getByRole("link", { name: "Planes", exact: true }).filter({ visible: true }).click();
  await expect(ana).toHaveURL(`${traza.origin}/planes`);
});

/** The addresses that a sitemap lists. */
const listed = (sitemap: string) => [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map((found) => found[1]!);

test("los buscadores guardan solo datos de verdad", async ({ visitor }) => {
  const ana = await visitor();
  const read = async (path: string) => {
    const reply = await ana.request.get(path);
    return { status: reply.status(), text: await reply.text() };
  };
  expect((await read("/robots.txt")).text).toBe("User-agent: *\nDisallow: /\n");
  expect((await read("/sitemap.xml")).status).toBe(404);

  // The same figures from the portal are the ones of the State, and one name comes in capitals.
  portal.change("jbjy-vk9h", { nombre_entidad: "HOSPITAL SAN EJEMPLO E.S.E." }, "codigo_entidad = '709000202'");
  portal.change("uymx-8p3j", { nombre_entidad: "HOSPITAL SAN EJEMPLO E.S.E." }, "codigo_entidad = '709000202'");
  await traza.supply("vivo");
  const rules = (await read("/robots.txt")).text;
  expect(rules).toContain(`Sitemap: ${traza.origin}/sitemap.xml\n`);
  expect(rules).not.toMatch(/^Disallow: \/$/m);
  expect(rules).not.toMatch(/^Disallow: \/(mcp|\.well-known)/m);
  expect(listed((await read("/sitemap.xml")).text)).toEqual([`${traza.origin}/sitemap-paginas.xml`]);
  const pages = listed((await read("/sitemap-paginas.xml")).text);
  expect(pages).toContain(`${traza.origin}/planes`);

  // With the tables complete, every body with an answer has its page.
  await traza.supply("completos", "pagos", "contratos");
  await expect.poll(async () => listed((await read("/sitemap.xml")).text), { timeout: 90_000 }).toHaveLength(2);
  const bodies = listed((await read("/sitemap-entidades.xml")).text);
  expect(bodies).toContain(traza.origin + BODY);
  expect(bodies).toContain(`${traza.origin}/entidades/hospital-san-ejemplo-ese-709000202`);
  const closed = [...rules.matchAll(/^Disallow: (\/[^*\n]+)$/gm)].map((found) => found[1]!);
  for (const address of [...pages, ...bodies]) {
    expect(closed.filter((path) => new URL(address).pathname.startsWith(path)), address).toEqual([]);
    expect((await ana.goto(address))?.status(), address).toBe(200);
    await expect(canonical(ana)).toHaveAttribute("href", address);
    await expect(engines(ana)).toHaveCount(0);
    await expect(ana.locator('meta[property="og:title"]')).toHaveAttribute("content", await title(ana).innerText());
    await expect(ana.getByText("son inventadas")).toHaveCount(0);
  }
  await ana.goto(bodies.find((address) => address.includes("hospital"))!);
  await expect(title(ana)).toHaveText("¿Cuánto tarda en pagar el Hospital San Ejemplo E.S.E.?");
  await look(ana);
});
