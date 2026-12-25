/** Traza on one computer: the people who share it, the keys of other programs and the open pages. */
import { expect, test, type Page } from "@playwright/test";
import { button, createKey, heading, look, openPerson, person, role, takeAway, unique } from "./access.steps.js";

/** Adds someone from the team page and returns their name. */
async function add(page: Page, can: string): Promise<string> {
  const name = `Marta ${unique()}`;
  await page.goto("/team/agregar");
  await page.getByLabel("Nombre").fill(name);
  await role(page, can).check();
  await button(page, "Agregar").click();
  await expect(page.getByText(`Agregaste a ${name}`)).toBeVisible();
  return name;
}

async function useAs(page: Page, name: string) {
  await page.goto("/team");
  await button(page, `Usar como ${name}`).click();
  await expect(page.getByText(`Ahora usas Traza como ${name}`)).toBeVisible();
}

test("quien comparte el computador trabaja con su nombre y solo hace lo de su rol", async ({ page }) => {
  await page.goto("/team");
  const owner = await page.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("heading").innerText();
  await page.getByRole("link", { name: "Agregar a alguien" }).click();
  const name = `Marta ${unique()}`;
  await button(page, "Agregar").click();
  await expect(page.getByText("Completa este campo.")).toBeVisible();
  await page.getByLabel("Nombre").fill(name);
  await expect(role(page, "Lectura")).toBeChecked();
  await button(page, "Agregar").click();
  await expect(page.getByText(`Agregaste a ${name}`)).toBeVisible();
  await expect(person(page, name)).toContainText("Ve los casos, los informes y las fuentes, sin cambiar nada.");

  await person(page, name).getByRole("button", { name: `Usar como ${name}` }).click();
  await expect(page.getByText(`Ahora usas Traza como ${name}`)).toBeVisible();
  await expect(person(page, name)).toContainText("Eres tú");
  await expect(page.getByRole("link", { name: "Agregar a alguien" })).toBeHidden();
  await expect(page.getByRole("link", { name: owner })).toBeHidden();
  for (const path of ["/team/agregar", "/integrations", "/integrations/nueva"]) {
    expect((await page.goto(path))?.status(), path).toBe(403);
    await expect(heading(page, "No tienes acceso")).toBeVisible();
  }

  await useAs(page, owner);
  await expect(page.getByRole("link", { name: "Agregar a alguien" })).toBeVisible();
});

test("dos personas no pueden llamarse igual", async ({ page }) => {
  const name = await add(page, "Análisis");
  const refused = async (text: string, reason: string) => {
    await page.goto("/team/agregar");
    await page.getByLabel("Nombre").fill(text);
    await button(page, "Agregar").click();
    await expect(page.getByText(reason)).toBeVisible();
    await expect(page.getByLabel("Nombre")).toHaveValue(text);
  };
  await refused(name.toUpperCase().replace(" ", "  "), "Ya hay alguien con ese nombre.");
  await refused("Traza", "Con ese nombre firma Traza lo que hace sola.");
  // This one would be read from right to left.
  await refused(`\u202e${[...name].reverse().join("")}`, "Escribe un nombre con letras y sin signos invisibles.");
  // The history still names whoever left.
  await openPerson(page, name);
  await takeAway(page, name);
  await expect(page.getByText(`${name} ya no tiene acceso`)).toBeVisible();
  await refused(name, "Ese nombre es de alguien que ya no tiene acceso.");
});

test("dos cambios al mismo tiempo sobre alguien no se pisan", async ({ page, context }) => {
  const name = await add(page, "Lectura");
  await openPerson(page, name);
  const other = await context.newPage();
  await other.goto(page.url());
  await role(other, "Análisis").check();
  await button(other, "Guardar el rol").click();
  await expect(other.getByText(`${name} tiene ahora el rol Análisis`)).toBeVisible();

  await role(page, "Administración").check();
  await button(page, "Guardar el rol").click();
  await expect(page.getByRole("alert")).toContainText("cambió mientras lo veías");
  await page.reload();
  await expect(role(page, "Análisis")).toBeChecked();
  await expect(page.getByText("Quedó con acceso y rol Análisis")).toBeVisible();
});

test("quitar el acceso conserva el historial y se puede devolver", async ({ page }) => {
  const name = await add(page, "Revisión");
  await openPerson(page, name);
  await takeAway(page, name);
  await expect(page.getByText(`${name} ya no tiene acceso`)).toBeVisible();
  await expect(page.getByText("Quedó sin acceso")).toBeVisible();
  await page.goto("/team");
  await expect(button(page, `Usar como ${name}`)).toBeHidden();
  await page.getByText("Personas sin acceso").click();
  await expect(person(page, name)).toContainText("Su rol era Revisión.");

  await openPerson(page, name);
  await button(page, "Devolver el acceso").click();
  await expect(page.getByText(`${name} vuelve a tener acceso`)).toBeVisible();
  await expect(role(page, "Revisión")).toBeChecked();
  await page.getByLabel("Cómo aparece en Traza").fill(`${name} Ruiz`);
  await button(page, "Guardar el nombre").click();
  await expect(page.getByRole("heading", { name: `${name} Ruiz`, level: 1 })).toBeVisible();
  await expect(page.getByText("Cambió su nombre")).toBeVisible();
});

test("la persona dueña del computador no pierde el control", async ({ page }) => {
  await page.goto("/team");
  await page.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("link").click();
  await expect(page.getByText("Siempre conservas todo el acceso.")).toBeVisible();
  await expect(button(page, "Quitar el acceso")).toBeHidden();
  await expect(button(page, "Guardar el rol")).toBeHidden();
});

test("otro programa usa su clave solo para lo elegido y hasta que se revoca", async ({ page, playwright, baseURL }) => {
  const program = `Contabilidad ${unique()}`;
  await page.goto("/integrations/nueva");
  await page.getByLabel("Para qué programa es").fill(program);
  await page.getByLabel("Por qué la creas").fill("corto");
  await button(page, "Crear la clave").click();
  await expect(page.getByText("Escribe un poco más. El texto es demasiado corto.")).toBeVisible();
  await page.getByLabel("Por qué la creas").fill("Conciliar los casos con contabilidad");
  await button(page, "Crear la clave").click();
  await expect(page.getByText("Elige al menos un permiso.")).toBeVisible();

  const key = await createKey(page, program, ["Crear informes"]);
  await expect(page.getByText("Leer los casos, leer los informes, crear informes")).toBeVisible();

  const other = await playwright.request.newContext({ baseURL, extraHTTPHeaders: { authorization: `Bearer ${key}` } });
  const me = await other.get("/v1/me");
  expect(me.status()).toBe(200);
  const { principal_type, permissions } = await me.json();
  expect(principal_type).toBe("api_client");
  expect([...permissions].sort()).toEqual(["case:read", "report:create", "report:read"]);
  // The key can neither look at the team nor make itself a better one.
  expect((await other.get("/v1/identity/members")).status()).toBe(403);
  expect((await other.get("/v1/service-accounts")).status()).toBe(403);
  const better = { display_name: "Otra clave", scopes: ["case:read", "case:write"], reason: "Quiero más permisos" };
  const asked = await other.post("/v1/service-accounts", { data: better, headers: { "idempotency-key": `mas-${unique()}` } });
  expect(asked.status()).toBe(403);
  // Nor does it open the pages, which are for people.
  expect((await other.get("/integrations")).status()).toBe(403);
  // One letter of difference is another key.
  const almost = { authorization: `Bearer ${key.slice(0, -1)}${key.endsWith("A") ? "B" : "A"}` };
  expect((await other.get("/v1/me", { headers: almost })).status()).toBe(401);

  await page.goto("/integrations");
  expect(await page.content()).not.toContain(key);
  const row = page.getByRole("row").filter({ hasText: program });
  await row.getByRole("button", { name: "Revocar" }).click();
  const dialog = page.getByRole("dialog", { name: `Revocar ${program}` });
  await dialog.getByLabel("Por qué la revocas").fill("El programa ya no se usa");
  await dialog.getByRole("button", { name: "Revocar la clave" }).click();
  await expect(page.getByText(`Revocaste la clave de ${program}`)).toBeVisible();
  await expect(row).toBeHidden();
  const after = await other.get("/v1/me");
  expect(after.status()).toBe(401);
  expect(await after.text()).not.toContain(key);
  await other.dispose();
});

test("una clave deja de servir cuando quien la creó pierde el acceso", async ({ page, playwright, baseURL }) => {
  await page.goto("/team");
  const owner = await page.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("heading").innerText();
  const admin = await add(page, "Administración");
  await useAs(page, admin);
  const program = `Tablero ${unique()}`;
  const key = await createKey(page, program, ["Leer los casos"]);
  const other = await playwright.request.newContext({ baseURL, extraHTTPHeaders: { authorization: `Bearer ${key}` } });
  expect((await other.get("/v1/me")).status()).toBe(200);

  await useAs(page, owner);
  await openPerson(page, admin);
  await takeAway(page, admin);
  await expect(page.getByText(`${admin} ya no tiene acceso`)).toBeVisible();
  expect((await other.get("/v1/me")).status()).toBe(401);
  await page.goto("/integrations");
  await expect(page.getByRole("row").filter({ hasText: program })).toContainText("Quien la creó ya no puede dar estos permisos");

  await openPerson(page, admin);
  await expect(page.getByText("También vuelven a funcionar las claves que creó y nadie revocó.")).toBeVisible();
  await button(page, "Devolver el acceso").click();
  await expect(page.getByText(`${admin} vuelve a tener acceso`)).toBeVisible();
  expect((await other.get("/v1/me")).status()).toBe(200);
  await other.dispose();
});

test("aquí nadie entra, sale ni paga", async ({ page }) => {
  await page.goto("/entrar?volver=/team");
  await expect(page).toHaveURL(/\/team$/);
  await page.goto("/salir");
  await expect(heading(page, "Aquí no hay sesión que cerrar")).toBeVisible();
  await page.getByRole("link", { name: "Ir a Equipo" }).click();
  await expect(page.getByRole("heading", { name: "Equipo", level: 1 })).toBeVisible();
  await page.goto("/suscripcion");
  await expect(heading(page, "Esta instalación no necesita suscripción")).toBeVisible();
});

test("todo se puede hacer sin scripts", async ({ browser, baseURL }) => {
  const context = await browser.newContext({ baseURL, javaScriptEnabled: false });
  const page = await context.newPage();
  const name = await add(page, "Lectura");
  await openPerson(page, name);
  await role(page, "Revisión").check();
  await button(page, "Guardar el rol").click();
  await expect(page.getByText(`${name} tiene ahora el rol Revisión`)).toBeVisible();
  await takeAway(page, name);
  await expect(page.getByText(`${name} ya no tiene acceso`)).toBeVisible();
  await button(page, "Devolver el acceso").click();
  await expect(page.getByText(`${name} vuelve a tener acceso`)).toBeVisible();
  const key = await createKey(page, `Sin scripts ${unique()}`, ["Leer los casos"]);
  expect(key.length).toBeGreaterThan(40);
  await context.close();
});

test("se puede agregar a alguien con el teclado", async ({ page }) => {
  const name = `Teclado ${unique()}`;
  await page.goto("/team");
  await page.getByRole("link", { name: "Agregar a alguien" }).focus();
  await page.keyboard.press("Enter");
  await expect(heading(page, "Agregar a alguien")).toBeVisible();
  await page.getByLabel("Nombre").focus();
  await page.keyboard.type(name);
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowDown");
  await expect(role(page, "Análisis")).toBeChecked();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.getByText(`Agregaste a ${name}`)).toBeVisible();
  await expect(person(page, name)).toContainText("Análisis.");
});

test("las páginas caben en cualquier pantalla y se entienden sin verlas", async ({ page }) => {
  test.slow();
  await page.goto("/team");
  const mine = await page.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("link").getAttribute("href");
  const paths = [
    "/team", "/team/agregar", mine ?? "/team", "/integrations", "/integrations/nueva", "/suscripcion", "/salir",
    "/terminos", "/privacidad",
  ];
  for (const path of paths) {
    await page.goto(path);
    await look(page);
  }
});
