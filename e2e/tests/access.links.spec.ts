/** Traza on a server of the team, without accounts of another service: people enter with one-time links. */
import { expect, test as base, type BrowserContext, type Page } from "@playwright/test";
import { installation, type Installation } from "./access.servers.js";
import { button, heading, look, openPerson, person, role, takeAway, unique } from "./access.steps.js";

let traza: Installation;
/** Every link and session of these journeys. None may end in a log or in the database. */
const secrets = new Set<string>();

const test = base.extend<{ visitor: () => Promise<Page> }>({
  visitor: async ({ browser }, use) => {
    const contexts: BrowserContext[] = [];
    await use(async () => {
      const context = await browser.newContext({ baseURL: traza.origin });
      contexts.push(context);
      return context.newPage();
    });
    for (const context of contexts) {
      for (const { value } of await context.cookies(traza.origin)) if (value.length > 30) secrets.add(value);
      await context.close();
    }
  },
});

test.beforeAll(async () => {
  test.setTimeout(300_000);
  traza = await installation();
});
test.afterAll(() => traza?.stop());
test.beforeEach(() => test.slow());

const EXPIRED = "El enlace venció o ya se usó.";
const inside = (page: Page) => expect(page).toHaveURL(`${traza.origin}/`);

/** A link printed on the server. Without a name it is for the owner of the installation. */
async function printed(name = ""): Promise<string> {
  const link = await traza.link(name);
  secrets.add(new URL(link).searchParams.get("enlace") ?? "");
  return link;
}

async function follow(page: Page, link: string) {
  await page.goto(link);
  await page.getByRole("button", { name: /^Entrar como/ }).click();
}

/** Reads the link of someone, which is on the page only this time. */
async function linkFor(page: Page, name: string): Promise<string> {
  await expect(heading(page, `Enlace para ${name}`)).toBeVisible();
  const link = await page.getByLabel("Enlace para entrar").inputValue();
  secrets.add(new URL(link).searchParams.get("enlace") ?? "");
  return link;
}

/** Adds someone and returns the link that would be sent to them. */
async function add(page: Page, name: string, can: string): Promise<string> {
  await page.goto("/team/agregar");
  await page.getByLabel("Nombre").fill(name);
  await role(page, can).check();
  await button(page, "Agregar y crear su enlace").click();
  return linkFor(page, name);
}

async function outside(page: Page) {
  await page.goto("/team");
  await expect(page).toHaveURL(`${traza.origin}/entrar?volver=%2Fteam`);
}

test("el enlace del servidor abre la sesión de su dueño una sola vez", async ({ visitor }) => {
  const owner = await visitor();
  await outside(owner);
  await look(owner);
  const link = await printed();
  // Opening the link is not using it. A chat application does the same to show a preview.
  await (await visitor()).goto(link);
  await owner.getByLabel("Tu enlace").fill(link);
  await button(owner, "Continuar").click();
  await expect(owner.getByText("La sesión dura 8 horas en este navegador.")).toBeVisible();
  await look(owner);
  await owner.getByRole("button", { name: /^Entrar como/ }).click();
  await expect(owner).toHaveURL(`${traza.origin}/team`);
  await expect(owner.getByText("Eres tú")).toBeVisible();

  const other = await visitor();
  await other.goto(link);
  await expect(other.getByText(EXPIRED)).toBeVisible();
  await other.getByLabel("Tu enlace").fill("hola");
  await button(other, "Continuar").click();
  await expect(other.getByText("Eso no es un enlace de Traza.")).toBeVisible();
  await outside(other);

  // Nobody pays here and nobody is invited by email.
  await owner.goto("/suscripcion");
  await expect(heading(owner, "Esta instalación no necesita suscripción")).toBeVisible();
  await owner.goto("/team/invitar");
  await expect(heading(owner, "Agregar a alguien")).toBeVisible();
  expect((await owner.goto("/team/organizaciones"))?.status()).toBe(404);
});

test("quien está dentro entra en otro equipo y puede cerrar todo a la vez", async ({ visitor }) => {
  const [owner, phone, other] = [await visitor(), await visitor(), await visitor()];
  await follow(owner, await printed());
  await inside(owner);
  const own = async () => {
    await owner.goto("/team");
    const me = owner.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("link");
    const name = await me.innerText();
    await me.click();
    await button(owner, "Crear un enlace").click();
    return linkFor(owner, name);
  };
  await follow(phone, await own());
  await inside(phone);

  // Closing everything also retires the link that was still waiting in some message.
  const unused = await own();
  await phone.goto("/salir");
  await expect(phone.getByText("Para volver a entrar vas a necesitar otro enlace.")).toBeVisible();
  await look(phone);
  await button(phone, "Cerrar todas mis sesiones").click();
  await expect(phone.getByText("Cerraste todas tus sesiones")).toBeVisible();
  await outside(owner);
  await other.goto(unused);
  await expect(other.getByText(EXPIRED)).toBeVisible();
});

test("lo que un equipo guarda para sí mismo no se ofrece a nadie", async ({ visitor }) => {
  const ana = await visitor();
  const main = ana.getByRole("main");
  for (const path of ["/", "/entidades", "/customers/709000201", "/contratos/CO1.PCCNTR.99010009"]) {
    await ana.goto(path);
    await expect(ana).toHaveURL(/\/entrar(\?volver=.+)?$/);
    await expect(ana.getByRole("link", { name: /Probar|Planes/ })).toHaveCount(0);
  }
  expect(await (await ana.request.get("/robots.txt")).text()).toBe("User-agent: *\nDisallow: /\n");
  for (const path of ["/sitemap.xml", "/.well-known/security.txt"]) expect((await ana.request.get(path)).status(), path).toBe(404);
  // Its pages say who answers here, which is nobody that Traza knows.
  await ana.goto("/seguridad");
  await expect(main).toContainText("Avísale a quien administra esta instalación");
  await look(ana);
  await ana.goto("/terminos");
  await expect(heading(ana, "Condiciones de uso")).toBeVisible();
  await expect(main).not.toContainText("Polar");
  await look(ana);
  await ana.goto("/privacidad");
  await expect(main).toContainText("Lo que guardas aquí se queda en esta instalación");
  await look(ana);
});

test("un enlace usado a la vez en dos navegadores abre uno solo", async ({ visitor }) => {
  const link = await printed();
  const pages = [await visitor(), await visitor()];
  for (const page of pages) await page.goto(link);
  await Promise.all(pages.map((page) => page.getByRole("button", { name: /^Entrar como/ }).click()));
  const where = await Promise.all(
    pages.map(async (page) => {
      await expect(page).not.toHaveURL(link);
      return page.url();
    }),
  );
  expect(where.sort()).toEqual([`${traza.origin}/`, `${traza.origin}/entrar?motivo=enlace`]);
});

test("cada persona entra con su enlace y pierde la sesión cuando cambia lo que puede hacer", async ({ visitor }) => {
  const [owner, marta] = [await visitor(), await visitor()];
  await follow(owner, await printed());
  await inside(owner);
  const name = `Marta ${unique()}`;
  const first = await add(owner, name, "Revisión");
  await look(owner);
  await follow(marta, first);
  await inside(marta);
  await marta.goto("/team");
  await expect(person(marta, name)).toContainText("Eres tú");
  await expect(marta.getByRole("link", { name: "Agregar a alguien" })).toBeHidden();
  expect((await marta.goto("/team/agregar"))?.status()).toBe(403);

  await openPerson(owner, name);
  await role(owner, "Administración").check();
  await button(owner, "Guardar el rol").click();
  await expect(owner.getByText(`${name} tiene ahora el rol Administración`)).toBeVisible();
  await outside(marta);

  // A new link retires the one that nobody used, and losing the access retires both.
  await button(owner, "Crear un enlace").click();
  const second = await linkFor(owner, name);
  await openPerson(owner, name);
  await button(owner, "Crear un enlace").click();
  const third = await linkFor(owner, name);
  await marta.goto(second);
  await expect(marta.getByText(EXPIRED)).toBeVisible();
  await openPerson(owner, name);
  await takeAway(owner, name);
  await expect(owner.getByText(`${name} ya no tiene acceso`)).toBeVisible();
  await marta.goto(third);
  await expect(marta.getByText(EXPIRED)).toBeVisible();
  await outside(marta);
});

test("quien deja de administrar no entra con el enlace que hizo para otra persona", async ({ visitor }) => {
  const [owner, marta] = [await visitor(), await visitor()];
  await follow(owner, await printed());
  await inside(owner);
  const [name, other] = [`Marta ${unique()}`, `Pedro ${unique()}`];
  await follow(marta, await add(owner, name, "Administración"));
  await inside(marta);
  const kept = await add(marta, other, "Revisión");
  await openPerson(owner, name);
  await expect(owner.getByText("Al quitar el acceso se cierran sus sesiones y dejan de funcionar las claves y los enlaces que creó.")).toBeVisible();
  await takeAway(owner, name);
  await expect(owner.getByText(`${name} ya no tiene acceso`)).toBeVisible();
  await marta.goto(kept);
  await expect(marta.getByText(EXPIRED)).toBeVisible();
  await outside(marta);
});

test("administrar no alcanza a quien controla la instalación", async ({ visitor }) => {
  const [owner, marta] = [await visitor(), await visitor()];
  await follow(owner, await printed());
  await owner.goto("/team");
  const mine = await owner.getByRole("listitem").filter({ hasText: "Eres tú" }).getByRole("link").getAttribute("href");
  const name = `Marta ${unique()}`;
  await follow(marta, await add(owner, name, "Administración"));
  await marta.goto(mine ?? "");
  await expect(marta.getByText("Siempre conserva todo el acceso.")).toBeVisible();
  for (const action of ["Crear un enlace", "Quitar el acceso", "Guardar el rol"]) {
    await expect(button(marta, action)).toBeHidden();
  }
  // Asking for it without the button is refused too: a link would be as good as being that person.
  await openPerson(marta, name);
  const form = marta.locator("form").filter({ has: button(marta, "Crear un enlace") });
  await form.evaluate((form, action) => form.setAttribute("action", action), `${mine}/enlace`);
  await button(marta, "Crear un enlace").click();
  await expect(marta.getByRole("alert")).toHaveText("Esa persona puede hacer más que tú.");
});

test("los enlaces y las sesiones vencen", async ({ visitor }) => {
  const owner = await visitor();
  const late = await printed();
  traza.expire("identity_entry_link");
  await owner.goto(late);
  await expect(owner.getByText(EXPIRED)).toBeVisible();
  await follow(owner, await printed());
  await inside(owner);
  traza.expire("identity_entry_session");
  await outside(owner);
});

test("ningún enlace ni sesión queda escrito", async () => {
  const written = await traza.written();
  expect(secrets.size).toBeGreaterThan(5);
  for (const secret of secrets) expect(written.some((part) => part.includes(secret))).toBe(false);
  expect(traza.log()).not.toMatch(/[?&]enlace=/);
});
