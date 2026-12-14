// Disposable acceptance deployment only. Read its disposable workspace admin login from stdin.

import { chromium } from "playwright";
import assert from "node:assert/strict";

const origin = "https://localhost:9443";
const title = "Verificación de entregas " + Date.now();
let credential = "";
for await (const chunk of process.stdin) credential += chunk;
assert(credential.trim().length > 12, "Acceptance login missing");
assert(/^[A-Za-z0-9+/]{43}=$/.test(process.env.TRAZA_QA_SPKI));
const browser = await chromium.launch({channel:"chrome", args:["--ignore-certificate-errors-spki-list="+process.env.TRAZA_QA_SPKI]});
const context = await browser.newContext({viewport:{width:1366,height:900}});
const page = await context.newPage();
page.setDefaultTimeout(35000);
const btn = name => page.getByRole("button",{name}).first();
const tab = name => page.getByRole("tab",{name,exact:true}).click();
const field = name => page.getByLabel(name).first();
page.on("pageerror", e=>console.log("Page error",e.name));
page.on("response", async r=>{
  if(r.status()>=400 && ![401,404].includes(r.status())) {
    const detail = await r.json().catch(()=>null);
    console.log("Request failed",r.status(),detail?.error?.code);
  }
});
try {
  await page.goto(origin+"/cases",{waitUntil:"networkidle"});
  await page.getByText("Acceso de operador",{exact:true}).first().click();
  await field("Credencial privada del operador").fill(credential.trim());
  credential="";
  await btn(/^Conectar$/).click();
  await page.locator(".workspace-header").getByRole("button",{name:"Cerrar sesión"}).waitFor();
  console.log("Workspace administrator signed in");
  {
    await page.getByRole("link",{name:/Encontrar clientes/}).first().click();
    for(const [label,value] of [["Tipo de oferta","goods"],["Canal del comprador","public_institutions"],["Industria del comprador","unknown"],["Etapa de la fuente","processes"],["Año explícito","2026"],["Ubicación del comprador","national"]])
      await field(label).selectOption(value);
    await field("Frase pública").fill("computadores");
    await field("Especificación PRIVADA").fill("Verificar términos de entrega y soporte");
    await btn(/^Consultar fuente pública/).click();
    await page.locator(".buyer-list input").first().check({timeout:65000});
    await field("Título del caso privado").fill(title);
    await btn("Guardar selección y verificar persistencia").click();
    await btn("Selección guardada y verificada").waitFor();
    await page.getByRole("link",{name:"Abrir caso y asignar seguimiento"}).click();
    await tab("Tareas");
    await btn("Añadir tarea").click();
    await field(/^Tarea$/).fill("Confirmar el cronograma con el comprador");
    await field("Fecha límite").fill(new Date(Date.now()+604800000).toISOString().slice(0,10));
    await btn("Guardar seguimiento en este caso").click();
    await page.getByRole("link",{name:"Oportunidad y calificación"}).waitFor();
    console.log("Selection, case and follow-up saved");
  }
  const configure = () => page.getByRole("link", {name:"Configurar entregas de este caso"}).click();
  await configure();
  const id = await field("Identificador del caso").inputValue();
  assert(id.length);
  assert.equal(await field("Receptor aprobado").inputValue(),"traza");
  await field("Nombre de la suscripción").fill(title);
  const activate = btn("Activar entregas automáticas");
  assert(await activate.isDisabled());
  await field(/Autorizo el envío/).check();
  await activate.click();
  await page.getByText(/Entregas automáticas activadas/).waitFor();
  assert.equal(await page.getByText(/Secreto de firma, disponible/).count(),0);
  console.log("Opt-in confirmed");
  await page.goBack();
  await tab("Revisión y decisión");
  await field(/^Resultado/).selectOption("needs_information");
  await field(/^Razón de la decisión$/).fill("Falta confirmar la cobertura de la garantía.");
  await btn("Guardar nueva revisión").click();
  await page.getByText("Hay cambios sin guardar en el caso.").waitFor({state:"hidden"});
  await configure();
  const row=page.getByRole("listitem").filter({hasText:"caso "+id}).filter({hasText:"Ver intentos"});
  await row.first().waitFor();
  console.log("Revision queued");
  await row.filter({hasText:"Aceptada por el receptor"}).first().waitFor({timeout:220000});
  await row.first().getByRole("button",{name:"Ver intentos"}).click();
  await page.getByText(/Intento 1: accepted.*HTTP 200/).waitFor();
  console.log("Receiver accepted", (await row.first().innerText()).match(/evt_[a-f0-9]{40}/)[0]);
  await field(/Razón para revocar/).fill("Cierre de la verificación del receptor");
  const sub=page.getByRole("listitem").filter({hasText:title}).filter({hasText:"receptor traza"});
  await sub.getByRole("button",{name:"Revocar"}).click();
  await sub.getByText("Revocada",{exact:false}).first().waitFor();
  console.log("Opt-out confirmed");
} catch(error) {
  console.log("UI", (await page.getByRole("button").allTextContents()).slice(-9));
  console.log("Status", (await page.getByRole("status").allTextContents()).map(s=>s.slice(0,160)));
  throw error;
} finally {
  await browser.close();
}
