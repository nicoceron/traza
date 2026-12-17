// Run against a local demo with --with-company-directory --with-provisioner. Writes a local case and organization. No invitations are sent.
import assert from "node:assert/strict";
import { readFile, stat } from "node:fs/promises";
import { chromium } from "playwright";

const port = Number(process.env.TRAZA_WEB_PORT ?? 3000);
assert(Number.isInteger(port) && port > 0 && port < 65536);
const live = process.argv.includes("--live-public");
const base = live ? "https://traza.nicocerond.workers.dev" : `http://127.0.0.1:${port}`;
const publicOnly = live || process.argv.includes("--public-only");
const tokenFile = new URL("../../artifacts/local-demo/state/bootstrap-api-token", import.meta.url);
const browser = await chromium.launch({ channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1366, height: 850 } });
const errors = [];
const privateText = "Especificación reservada de prueba " + Date.now();
page.setDefaultTimeout(15000);
if (live) page.setDefaultNavigationTimeout(120000);
page.on("pageerror", e => errors.push(e.name));
page.on("request", request => {
  if (decodeURIComponent(request.url().replaceAll("+", " ")).includes(privateText)) errors.push("private query");
});
page.on("response", async r => {
  if (live && r.status() === 401 && new URL(r.url()).searchParams.get("path")==="/v1/auth/session"
      && (await r.json().catch(()=>null))?.error?.code==="SESSION_INVALID") return;
  if (r.status() === 404 && new URL(r.url()).searchParams.get("path")?.startsWith("/v1/drafts/")
      && (await r.json().catch(() => null))?.error?.code === "DRAFT_NOT_FOUND") return;
  // An opportunity saved without an assigned workflow falls back to its evidence.
  if (r.status() === 404 && new URL(r.url()).searchParams.get("path")?.startsWith("/v1/workflows/")
      && (await r.json().catch(() => null))?.error?.code === "WORK_NOT_FOUND") return;
  if (r.status() >= 400) errors.push([new URL(r.url()).searchParams.get("path"), r.status()]);
});
const button = name => page.getByRole("button", { name }).first();
const field = name => page.getByLabel(name).first();
const goto = path => page.goto(base + path, { waitUntil: "networkidle" });
async function connect(file = tokenFile) {
  await page.getByText("Acceso de operador", {exact:true}).first().click();
  assert.equal((await stat(file)).mode & 0o077, 0);
  await field("Credencial privada del operador").fill((await readFile(file,"utf8")).trim());
  await button(/^Conectar$/).click();
  await button("Cerrar acceso privado").waitFor();
}
async function lookup(target = /^Consultar fuente pública/) {
  const start = Date.now();
  const wait = page.waitForResponse(r => r.status() !== 202 &&
    new URL(r.url()).searchParams.get("path") === "/v1/buyer-discovery", {timeout:180000});
  await button(target).click();
  const response = await wait;
  const {snapshot,cache_state,error} = await response.json();
  if (live) {
    console.log("Buyer response", response.headers()["cache-control"], response.headers()["cf-cache-status"], response.headers()["age"]);
    assert.match(response.headers()["cache-control"] ?? "", /\bno-store\b/i);
  }
  assert.ok(response.ok(), [response.status(), error?.code, error?.details?.cause_code].join(" "));
  const {scope,rows} = snapshot;
  console.log(scope.stage,scope.order ?? "source",scope.page ?? 1,rows.length,cache_state,Date.now()-start,"ms");
  await page.locator(".buyer-results").waitFor();
  await page.getByText("Página " + (scope.page ?? 1), {exact:true}).first().waitFor({timeout:3000}).catch(() => {
    assert(!snapshot.truncated && !scope.page);
  });
  assert.equal(await page.locator(".buyer-list li").count(),rows.length);
  assert.ok(rows.length <= 20);
  return snapshot;
}
async function mobile() {
  await page.setViewportSize({width:375,height:812});
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth),375);
  await page.setViewportSize({width:1366,height:850});
}
async function operatorSetup() {
  await goto("/team");
  await connect(new URL("../secrets/organization-provisioner", tokenFile));
  const organization = "local-" + Date.now();
  const invite = field("Enlace del primer administrador");
  async function onboard(replace) {
    await field("Identificador de organización").fill(organization);
    await field("Correo del primer administrador").fill("prueba@example.invalid");
    if (replace) await field("Reemplazar mi invitación").check();
    await button(replace ? "Reemplazar invitación pendiente" : "Crear espacio e invitación").click();
    const link = await invite.inputValue();
    assert(link.startsWith(base + "/cases#invite="));
    await button("Ocultar y finalizar").click();
    await invite.waitFor({state:"detached"});
    return link;
  }
  const original = await onboard(false);
  const replacement = await onboard(true);
  assert(original !== replacement);
  await button("Cerrar acceso privado").click();
  console.log("Verified local workspace and first invitation replacement");
}
async function publicSearch() {
  await goto("/");
  await page.getByRole("link",{name:/Definir oferta y alcance/}).click();
  assert(await field("Especificación PRIVADA").isDisabled());
  if (!publicOnly) await connect();
  for(const [label,value] of [["Tipo de oferta","goods"],["Canal del comprador","public_institutions"],["Industria del comprador","unknown"],["Etapa de la fuente","processes"],["Año explícito","2026"],["Ubicación del comprador","national"]]) await field(label).selectOption(value);
  await field("Frase pública").fill("computadores");
  if (!publicOnly) await field("Especificación PRIVADA").fill(privateText);
  const first = await lookup();
  assert(first.truncated && first.scope.order === "recent");
  await page.locator(".buyer-list input").first().check();
  await button(/^Inspeccionar /).click();
  await page.getByRole("dialog").getByText(first.rows[0].buyer_name,{exact:true}).first().waitFor();
  await page.keyboard.press("Escape");
  await mobile();
  const second = await lookup(/^Siguiente$/);
  assert.equal(second.source_revision,first.source_revision);
  assert(second.rows.every(row=>!first.rows.some(prev=>prev.source_row_id===row.source_row_id)));
  await button(/^Anterior$/).click();
  await page.locator(".buyer-list input:checked").waitFor();
  const download=page.waitForEvent("download");
  await button(/^Descargar CSV/).click();
  const csv = await readFile(await (await download).path(),"utf8");
  assert(csv.includes(first.rows[0].record_id) && csv.includes(first.snapshot_id) && !csv.includes(privateText));
  assert(csv.includes(first.source_url) && csv.includes("Colombia Compra Eficiente"));
  assert(csv.includes("https://creativecommons.org/licenses/by-sa/4.0/"));
  for (const [stage,order] of [["processes","upcoming"],["contracts","upcoming"],["contracts","recent"],["plans",null]]) {
    await field("Etapa de la fuente").selectOption(stage);
    if (order) await field("Fechas y orden").selectOption(order);
    const snapshot = await lookup();
    assert.equal(snapshot.scope.stage,stage);
    assert.equal(snapshot.scope.order ?? null,order);
    if (order === "upcoming") {
      const start = Date.parse(snapshot.scope.window_start);
      for (const row of snapshot.rows) {
        const published = Date.parse(row.end_date.slice(0,10));
        assert(published >= start && published < start + 90 * 86400000);
      }
    }
  }
  console.log("Verified SECOP dates, paging, inspection, selection and CSV");
  if (publicOnly) return;
  await field("Etapa de la fuente").selectOption("processes");
  await lookup();
  await page.locator(".buyer-list input").first().check();
  await field("Título del caso privado").fill("Seguimiento de compra de computadores");
  await button("Guardar selección y verificar persistencia").click();
  await button("Selección guardada y verificada").waitFor();
  const id = await field("ID del caso para reabrir evidencia").inputValue();
  assert(id);
  await button("Cerrar acceso privado").click();
  await page.getByText("Acceso de operador",{exact:true}).first().waitFor();
  assert.equal(await field("Especificación PRIVADA").inputValue(),"");
  await page.reload({waitUntil:"networkidle"});
  await connect();
  await field("ID del caso para reabrir evidencia").fill(id);
  await button("Reabrir evidencia de oportunidad").click();
  await page.getByText("Especificación y nota privadas del cliente",{exact:true}).click();
  await page.locator("p.buyer-literal").filter({hasText:privateText}).waitFor();
  await page.getByRole("link",{name:"Abrir caso y asignar seguimiento"}).click();
  await page.getByText("Iniciar calificación comercial",{exact:true}).waitFor();
  assert.equal(new URL(page.url()).pathname, "/cases/" + id);
  const tasks = page.getByRole("tab",{name:"Tareas",exact:true});
  const taskTitle = "Confirmar el cronograma con el comprador";
  await tasks.click();
  await button("Añadir tarea").click();
  await field(/^Tarea$/).fill(taskTitle);
  await field("Fecha límite").fill(new Date(Date.now()+7*86400000).toISOString().slice(0,10));
  await button("Guardar seguimiento en este caso").click();
  await page.getByRole("link",{name:"Oportunidad y calificación"}).waitFor();
  await page.getByRole("link",{name:"Biblioteca de casos",exact:true}).first().click();
  await page.locator(".library-table").getByRole("link",{name:"Seguimiento de compra de computadores"}).first().waitFor();
  await page.locator(".library-table").locator('a[href="/cases/' + id + '/opportunity"]').click();
  const savedTask = page.getByRole("region",{name:"Tareas de la oportunidad"}).getByText(taskTitle,{exact:true});
  await savedTask.waitFor();
  await page.getByText("Observación pública guardada y recibos",{exact:true}).click();
  await button("Comparar con la búsqueda guardada").click();
  await page.getByText(/^Comparación de la página 1/).waitFor({timeout:65000});
  await savedTask.waitFor();
  console.log("Verified saved search replay from the case library");
  await page.waitForLoadState("networkidle");
  console.log("Verified private save, logout, reload, exact case readback and follow-up task via library");
  await page.locator(".workspace-header").getByRole("button",{name:"Cerrar sesión"}).click();
  await savedTask.waitFor({state:"detached"});
  await page.getByText("Acceso de operador",{exact:true}).first().waitFor();
}
function verifyListScope(value) {
  const [ofac, un] = value.checks;
  assert.equal(ofac.source_id, "OFAC_SDN");
  console.log("OFAC",ofac.status,ofac.cache_status,ofac.primary_organizations_checked,ofac.errors);
  assert(ofac.primary_organizations_checked > 0 && !ofac.errors.length);
  assert.equal(ofac.aliases_complete, true);
  assert(ofac.strong_aliases_checked > 0);
  assert.equal(ofac.clearance, false);
  console.log("Verified strong aliases",ofac.strong_aliases_checked);
  assert.equal(un.source_id, "UN_SECURITY_COUNCIL");
  assert.equal(un.status, "unavailable");
  assert.deepEqual(un.errors, ["UN_MANUAL_REVIEW_REQUIRED"]);
  assert.equal(un.primary_organizations_checked, 0);
  assert.equal(un.clearance, false);
  assert.deepEqual(un.evidence, []);
  assert.deepEqual(un.candidates, []);
}

async function publicScreening() {
  await goto("/screening");
  await page.getByText(/^Consulta manual independiente/).click();
  const link = page.getByRole("link",{name:/consulta manual en el sitio del Consejo/});
  assert.equal(await link.getAttribute("href"),"https://main.un.org/securitycouncil/en/content/un-sc-consolidated-list");
  await field("Nombre de organización para revisar").fill("ECOPETROL");
  const result = page.waitForResponse(r => new URL(r.url()).searchParams.get("path")==="/v1/organizations/screening",{timeout:110000});
  await button("Consultar OFAC").click();
  const response = await result;
  assert(response.ok(), "List lookup returned "+response.status());
  if (live) assert.match(response.headers()["cache-control"] ?? "", /\bno-store\b/i);
  verifyListScope(await response.json());
  await page.getByRole("region",{name:"OFAC · SDN"}).waitFor();
  console.log("Verified OFAC results and manual UN handoff");
}

async function supplierSearch() {
  await goto("/suppliers");
  await field("Razón social o NIT").fill("ecopetrol");
  await button(/^Buscar empresas$/).click();
  await button(/ECOPETROL/i).click();
  await button("Añadir a la lista").click();
  await page.getByRole("link",{name:"Revisar esta identidad seleccionada"}).click();
  await page.getByLabel("Empresa del directorio aceptado").waitFor();
  await mobile();
  for (const [tab,label] of [["Supersociedades","Consultar observaciones del candidato"],["Contratación","Consultar contratos"],["Verificar listas","Consultar OFAC"]]) {
    await page.getByRole("tab",{name:tab}).click();
    const wait = page.waitForResponse(r => new URL(r.url()).searchParams.get("path")?.includes("/v1/organizations/"), {timeout:108000});
    await page.getByRole("button",{name:label,exact:true}).click();
    const response = await wait;
    assert(response.ok(),tab + " " + response.status());
    const value = await response.json();
    if (tab === "Supersociedades") await page.getByRole("region",{name:"Observaciones de Supersociedades"}).waitFor();
    if (tab === "Contratación") assert(Array.isArray(value.contracts));
    if (tab === "Verificar listas") verifyListScope(value);
    await page.waitForLoadState("networkidle");
  }
  console.log("Verified supplier discovery, shortlist, corporate observations, contract and list lookups");
}
try {
  await goto("/suscripcion");
  await page.getByText("US$99",{exact:true}).waitFor();
  if (live) {
    await page.locator(".plan-offer").getByText(/Adjunta documentos de hasta 10 MB por archivo/).waitFor();
    assert(!(await page.locator("body").innerText()).includes("48 MiB"));
    const signup = button("Crear mi espacio con Google");
    await signup.waitFor();
    assert(await signup.isDisabled());
    await page.getByRole("checkbox",{name:/Acepto los/}).check();
    assert(await signup.isEnabled());
    await page.getByRole("checkbox",{name:/Acepto los/}).uncheck();
  } else {
    await page.getByText(/registro de pago no está habilitado/).waitFor();
  }
  assert.equal(await page.getByRole("button",{name:/Suscribirme/}).count(),0);
  await mobile();
  await page.getByRole("link",{name:"Términos, cancelaciones y soporte"}).click();
  await page.getByText("Pago y renovación",{exact:true}).waitFor();
  await page.getByRole("heading",{name:"Fuentes, créditos y licencias"}).waitFor();
  for (const id of ["9sue-ezhx","p6dx-8zbt","jbjy-vk9h","qmzu-gj57","6cat-2gcs","uejq-wxrr","thwd-ivmp"]) {
    assert.equal(await page.locator('#fuentes a[href="https://www.datos.gov.co/d/'+id+'"]').count(),1);
  }
  const contact = await page.locator('a[href^="mailto:"]').getAttribute("href");
  assert.match(contact,/^mailto:.+@.+/);
  await mobile();
  await page.getByRole("link",{name:"Privacidad",exact:true}).first().click();
  await page.getByText("Conservación y derechos",{exact:true}).waitFor();
  const privacy = page.getByRole("link",{name:"datos@cobrify.co"});
  assert.equal(await privacy.getAttribute("href"), "mailto:datos@cobrify.co?subject=Privacidad%20Traza");
  await page.getByText(/Carrera 55A # 188-41, Bogotá D.C., Colombia/).waitFor();
  assert.equal(await page.getByRole("link",{name:"+57 313 234 0197"}).getAttribute("href"),"tel:+573132340197");
  assert.notEqual(contact.split("?")[0], "mailto:datos@cobrify.co");
  assert.equal(await page.locator('footer a[href^="mailto:"]').getAttribute("href"),contact);
  await page.getByRole("link",{name:"Fuentes, créditos y licencias"}).click();
  await page.locator("#fuentes").waitFor();
  assert.equal(new URL(page.url()).hash,"#fuentes");
  await goto("/privacidad");
  await mobile();
  await page.getByRole("link",{name:"Soporte y estado",exact:true}).first().click();
  await page.getByRole("heading",{name:"Soporte y estado",exact:true}).waitFor();
  assert.equal(await page.locator('a[href^="mailto:"]').getAttribute("href"),contact);
  await mobile();
  console.log("Verified public offer, signed-out checkout guard, support and privacy at mobile width");
  if (!publicOnly) await operatorSetup();
  await publicSearch();
  if (publicOnly) await publicScreening();
  if (!publicOnly) {
    await supplierSearch();
    await goto("/sources");
    await button(/^SECOP$/).click();
    await page.locator(".catalog-card").filter({hasText:/SECOP/i}).first().getByRole("button").click();
    await page.getByRole("dialog").getByText("Abrir página del productor").waitFor();
    await page.waitForLoadState("networkidle");
    await goto("/markets");
    await page.getByRole("heading",{name:"Territorio y mercado",exact:true}).waitFor();
    const department = page.locator(".territory-selector select").first();
    const option = department.locator("option").filter({hasText:/Antioquia/i});
    await department.selectOption(await option.getAttribute("value"));
    await page.locator(".territory-hero").filter({hasText:/Antioquia/i}).waitFor();
    await page.getByText(/^PIB ·/).first().waitFor();
    await page.waitForLoadState("networkidle");
    console.log("Verified SECOP catalog entry and Antioquia economic profile");
  }
  assert.deepEqual(errors,[]);
  console.log("Client journey passed");
} finally {
  if (errors.length) console.log(errors);
  await browser.close();
}
