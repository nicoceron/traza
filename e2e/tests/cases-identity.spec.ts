/** Whether two saved records are the same company, who decides it and when it stops counting. */
import { expect, test, type Page } from "@playwright/test";
import { company, marta, openCounterparty, person, press, said, section, unique } from "./cases.js";

test.describe.configure({ mode: "parallel" });

const idOf = (path: string) => path.split("/").at(-1) as string;

/** The company record that a case was opened with. */
async function recordOf(page: Page, path: string): Promise<string> {
  const reply = await page.request.get(`/v1/workflows/${idOf(path)}`);
  const { evidence } = (await reply.json()) as { evidence: { evidence_id: string; kind: string }[] };
  return evidence.find((item) => item.kind === "directory")!.evidence_id;
}

/** Finds a record kept in another case and opens both side by side. */
async function compareWith(page: Page, path: string, name: string, other: string) {
  await page.goto(`${path}/evidencia`);
  await page.getByRole("link", { name: "Comparar con otros registros" }).click();
  await page.getByLabel("Buscar por nombre o NIT").fill(name);
  const found = page.locator("#registros").getByRole("listitem").filter({ hasText: name }).first();
  await found.getByRole("link").click();
  await expect(page.getByRole("table", { name: "Los dos registros" })).toBeVisible();
  // The newest case that keeps a record represents it. When it is another spec's, that spec may
  // hide it at any moment, so the comparison goes on with our own.
  const address = new URL(page.url());
  address.searchParams.set("con", idOf(other));
  address.searchParams.set("evidencia", await recordOf(page, other));
  if (address.href !== page.url()) await page.goto(address.href);
  return address.href;
}

/** Opens a counterparty case about each company and leaves both compared. */
async function propose(page: Page, second = "Oficina Clara", first = "Papeles del Llano") {
  const titles = [unique(`Contraparte ${first}`), unique(`Contraparte ${second}`)] as const;
  const path = await openCounterparty(page, titles[0], first);
  const other = await openCounterparty(page, titles[1], second);
  await page.goto(`/identity/comparar?case_id=${idOf(path)}&con=${idOf(other)}&evidencia=${await recordOf(page, other)}`);
  await page.getByLabel("Para qué necesitas saberlo").fill("Antes de pagarle la primera factura.");
  await page.getByLabel("Qué viste en los registros").fill("Venden lo mismo y alguien los confundió.");
  await press(page, "Dejarla para decidir");
  await said(page, "Comparación guardada");
  return { path, other, titles, address: new URL(page.url()).pathname };
}

async function conclude(page: Page, conclusion: string, why: string) {
  await page.getByRole("radio", { name: conclusion }).check();
  await page.getByLabel("En qué te basas").fill(why);
  await press(page, "Guardar la decisión");
}

test("two records are found, compared side by side and decided by a second person", async ({ page, browser }) => {
  const otherPath = await openCounterparty(page, unique("La otra contraparte"), "Oficina Clara");
  const path = await openCounterparty(page, unique("Contraparte por comparar"));
  const both = await compareWith(page, path, "Oficina Clara", otherPath);
  const facts = page.getByRole("table", { name: "Los dos registros" });
  await expect(facts.getByRole("row").filter({ hasText: "Nombre" })).toContainText(/Papeles del Llano.*Oficina Clara/s);
  await expect(section(page, "Lo que se puede ver")).toContainText("Los nombres no se parecen");
  await expect(section(page, "Lo que se puede ver")).toContainText("no decide nada");
  await press(page, "Dejarla para decidir");
  await expect(page.getByRole("alert").first()).toContainText("Completa este campo");
  await page.getByLabel("Para qué necesitas saberlo").fill("Antes de pagarle la primera factura.");
  await page.getByLabel("Qué viste en los registros").fill("Venden lo mismo y alguien los confundió.");
  await press(page, "Dejarla para decidir");
  await said(page, "Comparación guardada");
  const address = new URL(page.url()).pathname;
  await expect(page.locator("main")).toContainText("Nadie lo ha decidido todavía");

  const other = await marta(browser);
  await other.goto(`${path}/evidencia`);
  await expect(other.locator("main")).toContainText("1 comparación, 1 por decidir");
  await other.getByRole("link", { name: "Comparar con otros registros" }).click();
  await section(other, "Comparaciones que ya existen").getByRole("link").first().click();
  await conclude(other, "Es otra empresa", "Los certificados de existencia muestran dueños distintos.");
  await said(other, "Decisión guardada");
  await expect(other.locator("main")).toContainText(/Marta Ríos decidió el .* que son empresas distintas/);
  await expect(section(other, "Quién hizo qué")).not.toContainText("La misma persona");

  // The first person still had the comparison open. Their answer does not bury Marta's.
  await conclude(page, "Es la misma empresa", "El nombre comercial es el mismo.");
  await expect(page.getByRole("alert")).toContainText("Otra persona cambió esta comparación");
  await page.reload();
  await expect(page.locator("main")).toContainText("Marta Ríos decidió");
  // Comparing them again leads to the comparison that already exists.
  await page.goto(both);
  expect(new URL(page.url()).pathname).toBe(address);
});

test("the same NIT under another name comes first, and one person alone is said so", async ({ page }) => {
  const known = await page.request.get("/v1/organizations/discover", { params: { query: "Papelería Llanos", limit: 5 } });
  const { candidates } = (await known.json()) as { candidates: { candidate_id: string }[] };
  test.skip(candidates.length === 0, "this server's directory has no company under two names");
  const { address, path } = await propose(page, "Papelería Llanos");
  const seen = section(page, "Lo que se puede ver");
  await expect(seen).toContainText("Los dos tienen el NIT 999.000.101");
  await expect(seen).toContainText("El directorio tiene el NIT 999.000.101-0 con más de un nombre");
  await conclude(page, "Es la misma empresa", "El certificado muestra el cambio de nombre.");
  await said(page, "Decisión guardada");
  await expect(page.locator("main")).toContainText("que son la misma empresa");
  await expect(section(page, "Quién hizo qué")).toContainText("La misma persona los comparó y lo decidió");

  // The suggestion needs no search, because the NIT is the same.
  await page.goto(`/identity?case_id=${idOf(path)}`);
  await expect(page.locator("#registros").getByRole("listitem").first()).toContainText("Mismo NIT");
  const { record, effective_state } = (await (await page.request.get(`/v1/identity-mappings/${address.split("/").at(-1)}`)).json()) as {
    record: { canonical_merge: boolean; official_verification: boolean };
    effective_state: string;
  };
  expect([effective_state, record.canonical_merge, record.official_verification]).toEqual(["accepted", false, false]);
});

test("a comparison disappears with either of its cases", async ({ page, browser }) => {
  const { path, other, titles, address } = await propose(page);
  await page.goto(`/lifecycle/${idOf(other)}`);
  await page.getByRole("radio", { name: "Restringido" }).check();
  await page.getByLabel("Por qué lo cambias").fill("No debe consultarse mientras se revisa.");
  await press(page, "Guardar acceso y fecha");
  await said(page, "El caso quedó restringido");

  const reader = await marta(browser);
  expect((await reader.goto(address))?.status()).toBe(404);
  await reader.goto(`${path}/evidencia`);
  await expect(reader.locator("main")).not.toContainText("comparación");
  await reader.goto(`/identity?case_id=${idOf(path)}&q=Oficina`);
  await expect(reader.locator("main")).not.toContainText(titles[1]);
  const id = address.split("/").at(-1);
  for (const place of [`/v1/identity-mappings/${id}`, `/v1/identity-mappings/${id}/history`, `/v1/identity-mappings/${id}/conflicts`]) {
    expect((await reader.request.get(place)).status(), place).toBe(404);
  }
  const list = await reader.request.get("/v1/identity-mappings", { params: { subject_case_id: idOf(path) } });
  expect(await list.json()).toEqual({ items: [], next_cursor: null });
});

type Work = { case_id: string; revision: number; sha256: string; evidence: { evidence_id: string; sha256: string; kind: string }[] };

test("a repeated click or a lost answer compares two records once", async ({ page, browser }) => {
  const pointer = async (path: string) => {
    const work = (await (await page.request.get(`/v1/workflows/${idOf(path)}`)).json()) as Work;
    const item = work.evidence.find((one) => one.kind === "directory")!;
    return { case_id: work.case_id, work_revision: work.revision, work_sha256: work.sha256, evidence_id: item.evidence_id, evidence_sha256: item.sha256 };
  };
  const path = await openCounterparty(page, unique("Comparación repetida"));
  const other = await openCounterparty(page, unique("Comparación repetida, la otra"), "Oficina Clara");
  const body = { subject: await pointer(path), source: await pointer(other), purpose: "Antes de pagar.", rationale: "Venden lo mismo." };
  const key = `identidad-${idOf(path)}`;
  const send = (data: object) => page.request.post("/v1/identity-mappings", { headers: { "Idempotency-Key": key }, data });
  const answers = await Promise.all([1, 2, 3].map(() => send(body)));
  const records = await Promise.all(answers.map(async (reply) => (expect(reply.status(), await reply.text()).toBe(201), reply.json())));
  expect(records[1]).toEqual(records[0]);
  expect(records[2]).toEqual(records[0]);
  expect(records[0]).toMatchObject({ revision: 1, status: "unresolved", previous_sha256: null });
  const reused = await send({ ...body, purpose: "Otra cosa con la misma clave." });
  expect(await reused.json()).toMatchObject({ error: { code: "IDENTITY_OPERATION_MISMATCH" } });

  const again = await page.request.post("/v1/identity-mappings", { headers: { "Idempotency-Key": `${key}-2` }, data: body });
  expect(await again.json()).toMatchObject({ error: { code: "IDENTITY_MAPPING_EXISTS" } });
  const altered = { ...body.subject, evidence_sha256: "0".repeat(64) };
  const forged = await page.request.post("/v1/identity-mappings", { headers: { "Idempotency-Key": `${key}-3` }, data: { ...body, subject: altered } });
  expect(await forged.json()).toMatchObject({ error: { code: "IDENTITY_EVIDENCE_MISMATCH" } });
  const twice = await page.request.post("/v1/identity-mappings", { headers: { "Idempotency-Key": `${key}-4` }, data: { ...body, source: body.subject } });
  expect(await twice.json()).toMatchObject({ error: { code: "IDENTITY_DISTINCT_OBSERVATIONS_REQUIRED" } });

  // Only whoever sent it may ask what became of it.
  const stranger = await marta(browser);
  const asked = `/v1/identity-mapping-operations/${key}?request_sha256=${"0".repeat(64)}`;
  expect((await page.request.get(asked)).status()).toBe(409);
  expect((await stranger.request.get(asked)).status()).toBe(409);
  expect((await page.request.get(`/v1/identity-mapping-operations/${key}-9?request_sha256=${"0".repeat(64)}`)).status()).toBe(404);
});

test("a record that changes at its source reopens the case and the comparison", async ({ page, browser }) => {
  const { path, address } = await propose(page, "Papeles del Llano", "Construcciones Río Claro");
  await conclude(page, "Es otra empresa", "Una construye y la otra vende papel.");
  await said(page, "Decisión guardada");
  await page.goto(`${path}/evidencia`);
  await press(page, "Volver a leer el directorio");
  await expect(page.getByRole("dialog")).toContainText("las respuestas de las listas y la decisión empiezan de nuevo");
  await press(page.getByRole("dialog"), "Leer el directorio");
  const message = page.getByRole("status").filter({ hasText: "El registro" });
  await expect(message).toBeVisible();
  test.skip((await message.innerText()).includes("sigue igual"), "this server's directory never changes");

  await page.goto(`${path}/historial`);
  await expect(page.locator("main")).toContainText("Cambió en el directorio el registro de Construcciones Río Claro");
  await page.goto(address);
  await expect(page.locator("main")).toContainText("Lo que se decidió ya no cuenta");
  await expect(section(page, "Lo que cambió")).toContainText(/Dirección, antes Calle \d+ .* y ahora Calle \d+/);
  const { effective_state, record } = (await (await page.request.get(`/v1/identity-mappings/${idOf(address)}`)).json()) as {
    effective_state: string;
    record: { status: string };
  };
  expect([effective_state, record.status]).toEqual(["stale", "rejected"]);

  const other = await marta(browser);
  await other.goto(address);
  await other.getByLabel("Qué ves en los registros de ahora").fill("Solo cambió la dirección.");
  await press(other, "Comparar de nuevo");
  await said(other, "Comparación guardada");
  await expect(other.locator("main")).toContainText("Nadie lo ha decidido todavía");
  await expect(section(other, "Quién hizo qué")).toContainText("Marta Ríos los comparó de nuevo");
});

test("someone who prepares cases can compare records but not decide", async ({ page, browser }) => {
  const ana = await person(browser, "usr_ana");
  test.skip(!ana, "this server has no analyst");
  const { address } = await propose(ana!);
  await expect(ana!.locator("main")).toContainText("La decide alguien que pueda revisar identidades");
  await expect(ana!.getByRole("button", { name: "Guardar la decisión" })).toHaveCount(0);
  const { record } = (await (await ana!.request.get(`/v1/identity-mappings/${idOf(address)}`)).json()) as { record: { revision: number; sha256: string } };
  const refused = await ana!.request.post(`/v1/identity-mappings/${idOf(address)}/review`, {
    headers: { "Idempotency-Key": `ana-${idOf(address).slice(0, 40)}` },
    data: { expected_revision: record.revision, expected_sha256: record.sha256, decision: "accepted", rationale: "No debería poder." },
  });
  expect(refused.status()).toBe(403);
  await page.goto("/identity");
  await expect(page.getByRole("link", { name: /Papeles del Llano SAS y Oficina Clara Ltda/ }).first()).toBeVisible();
});

test("reading the same directory again changes nothing people concluded", async ({ page }) => {
  await company(page.request, "Papeles del Llano");
  const path = await openCounterparty(page, unique("Registro que no cambia"));
  await page.goto(`${path}/evidencia`);
  await press(page, "Volver a leer el directorio");
  await press(page.getByRole("dialog"), "Leer el directorio");
  await said(page, "El registro sigue igual");
  await page.goto(`${path}/historial`);
  await expect(page.locator("main")).toContainText("Se guardó sin cambios");
});
