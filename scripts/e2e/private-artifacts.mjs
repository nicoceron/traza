// Disposable acceptance deployment only. Read its generated analyst login from stdin.
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";
import { readFile } from "node:fs/promises";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { crc32, deflateSync } from "node:zlib";

const origin = "http://127.0.0.1:31742";
const title = "Evaluación documental de computadores";
let credential = "";
for await (const chunk of process.stdin) credential += chunk;
assert(credential.trim().length > 12, "Acceptance login missing");
const browser = await chromium.launch({channel:"chrome"});
const context = await browser.newContext({viewport:{width:1366,height:900}});
const page = await context.newPage();
page.setDefaultTimeout(16000);
const btn = name => page.getByRole("button",{name}).first();
const tab = name => page.getByRole("tab",{name,exact:true}).click();
const field = name => page.getByLabel(name).first();
const digest = data => createHash("sha256").update(data).digest("hex");
const download = async name => {
  const pending = page.waitForEvent("download");
  await btn(name).click();
  return readFile(await (await pending).path());
};
page.on("pageerror", e=>console.log("Page error",e.name));
page.on("response", async r=>{
  if(r.status()>=400 && ![401,404].includes(r.status())) {
    const detail = await r.json().catch(()=>null);
    console.log("Request failed",r.status(),detail?.error?.code);
  }
});
const issues = [];
async function inspect(label) {
  if(!process.argv.includes("--accessibility")) return;
  for(const width of [1366,375]){
    await page.setViewportSize({width,height:850});
    const report=await new AxeBuilder({page}).withTags(["wcag2a","wcag2aa","wcag21a","wcag21aa","wcag22aa"]).analyze();
    const overflow=await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth);
    console.log("Accessibility",label,width,report.violations.length,"overflow",overflow);
    if(overflow>0) {
      issues.push("overflow "+label);
      console.log(await page.evaluate(()=>[...document.querySelectorAll("main *")].filter(e=>e.getBoundingClientRect().right>innerWidth+1).map(e=>[e.tagName,e.className,Math.ceil(e.getBoundingClientRect().right)]).slice(-12)));
    }
    for(const item of report.violations) {
      console.log(item.id,item.nodes[0].target,item.nodes[0].failureSummary.slice(-165));
      issues.push(item.id);
    }
  }
  await page.setViewportSize({width:1366,height:900});
}
// Deterministic, incompressible RGB test charts. Six valid PNGs total over 50 MiB.
function chart(seed) {
  const u32 = n => { const bytes=Buffer.alloc(4); bytes.writeUInt32BE(n); return bytes; };
  const chunk = (tag,data) => {
    const content=Buffer.concat([Buffer.from(tag),data]);
    return Buffer.concat([u32(data.length),content,u32(crc32(content))]);
  };
  const w=1800,h=1700,stride=w*3+1;
  const pixels=Buffer.alloc(h*stride);
  for (let i=0;i<pixels.length;i++) {
    if (i%stride===0) continue;
    seed ^= seed<<13; seed ^= seed>>>17; seed ^= seed<<5;
    pixels[i]=seed&255;
  }
  return Buffer.concat([Buffer.from("89504e470d0a1a0a","hex"),
    chunk("IHDR",Buffer.concat([u32(w),u32(h),Buffer.from([8,2,0,0,0])])),
    chunk("IDAT",deflateSync(pixels,{level:1})),chunk("IEND",Buffer.alloc(0))]);
}
async function storageJourney(){
  const upload=process.argv.includes("--bulk");
  const removed=process.argv.includes("--after-delete");
  const remaining=process.argv.includes("--second-removal") ? 4 : 5;
  let total=0;
  for(let i=1;i<=6;i++){
    const name="control-archivo-"+i+".png";
    const button=btn(new RegExp(name));
    if (removed && i>remaining){
      assert.equal(await button.count(),0);
      await page.getByText(/eliminado/i).first().waitFor();
      console.log("Deleted name absent after recovery");
      continue;
    }
    const bytes=chart(i);
    total+=bytes.length;
    if(upload && !(await button.count())){
      await page.locator('input[type=file]').setInputFiles({name,mimeType:"image/png",buffer:bytes});
      await btn("Cargar a cuarentena").click();
      await button.waitFor({timeout:60000});
      await page.getByText(/Archivo recibido y en cuarentena/).waitFor();
    }
    await button.click();
    if(!upload){
      await btn("Descargar archivo verificado").waitFor({timeout:300000});
      assert.equal(digest(await download("Descargar archivo verificado")),digest(bytes));
    }
    console.log(upload?"Saved":"Recovered",name,bytes.length,digest(bytes));
  }
  if(!removed) assert(total>48*1024*1024);
  if(process.argv.includes("--delete")){
    await page.getByText("Eliminar contenido de este documento",{exact:true}).click();
    await field(/Motivo .mínimo 10 caracteres/).fill("Fin del ejercicio de recuperación local");
    await field(/Confirmo eliminar el contenido/).check();
    await btn(/^Eliminar contenido$/).click();
    await page.getByText(/Contenido eliminado. Se conserva/).waitFor({timeout:35000});
    await btn("Descargar archivo verificado").waitFor({state:"detached"});
    console.log("Deletion confirmed and download removed");
  }
  console.log("Storage bytes",total);
}
const restore=process.argv.includes("--restore");
const resume=process.argv.includes("--resume");
const files=process.argv.includes("--files-only");
try {
  await page.goto(origin+"/cases",{waitUntil:"networkidle"});
  await page.getByText("Acceso de operador",{exact:true}).first().click();
  await field("Credencial privada del operador").fill(credential.trim());
  credential="";
  await btn(/^Conectar$/).click();
  await page.locator(".workspace-header").getByRole("button",{name:"Cerrar sesión"}).waitFor();
  console.log("Analyst signed in");
  if(!resume && !restore && !files){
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
  } else {
    await page.locator(".library-table").getByRole("link",{name:title}).first().click();
    await page.getByRole("link",{name:"Página del caso",exact:true}).first().click();
  }
  if(!restore && !files) {
    await tab("Revisión y decisión");
    await field(/^Resultado/).selectOption("needs_information");
    await field(/^Razón de la decisión$/).fill("Falta confirmar la cobertura de la garantía.");
    if(await btn("Guardar nueva revisión").isEnabled()) {
      await btn("Guardar nueva revisión").click();
      await page.getByText("Hay cambios sin guardar en el caso.").waitFor({state:"hidden"});
    }
  }
  if(!files){
    await tab("Informes e historial");
    if(!restore && !process.argv.includes("--published")) await btn("Generar informe de esta revisión").click();
    else await btn("Consultar informes").click();
    await btn("Descargar PDF").waitFor({timeout:35000});
    await inspect("reports");
    const pdf = await download("Descargar PDF");
    assert.equal(pdf.subarray(0,5).toString(),"%PDF-");
    const html = await download("Descargar HTML");
    assert(html.toString().includes(title));
    console.log("Report PDF and HTML",pdf.length,html.length,digest(pdf),digest(html));
  }
  await tab("Documentos");
  if(process.argv.some(a=>["--bulk","--verify-bulk","--after-delete"].includes(a))){
    assert(files && !resume);
    await storageJourney();
  } else {
  const filename=process.argv.includes("--automatic") ? `seguimiento-${Date.now()}.pdf` : "soporte-aceptacion.pdf";
  let sentHash;
  if(!restore && !process.argv.includes("--uploaded")) {
    const source=await browser.newPage();
    await source.setContent("<h1>Traza soporte 84721</h1><p>Documento de conformidad comercial.</p>");
    const pdf=await source.pdf();
    await source.close();
    await page.locator('input[type=file]').setInputFiles({name:filename,mimeType:"application/pdf",buffer:pdf});
    await btn("Cargar a cuarentena").click();
    await page.getByText(/Archivo recibido y en cuarentena/).waitFor();
    assert.equal(await btn("Descargar archivo verificado").count(),0);
    sentHash=digest(pdf);
    console.log("Quarantine confirmed",sentHash);
  }
  await btn(new RegExp(filename)).click();
  const ready=page.getByRole("button",{name:new RegExp(filename)}).filter({hasText:"Capa de texto extraída"});
  if(process.argv.includes("--automatic")) {
    await ready.waitFor({timeout:220000});
  } else for(let i=0; i<45; i++){
    if(await ready.isVisible()) break;
    if(restore) throw new Error("Missing extracted content after recovery");
    await page.waitForTimeout(5000);
    await btn("Actualizar estados").click();
  }
  await ready.waitFor();
  await btn("Mostrar página 1").click();
  await page.getByText(/Traza soporte 84721/).first().waitFor();
  await inspect("documents");
  const file=await download("Descargar archivo verificado");
  assert.equal(file.subarray(0,5).toString(),"%PDF-");
  if(sentHash) assert.equal(digest(file),sentHash);
  console.log("Clean PDF after extraction",digest(file));
  }
  await page.locator(".workspace-header").getByRole("button",{name:"Cerrar sesión"}).click();
  await btn("Descargar archivo verificado").waitFor({state:"detached"});
  assert.deepEqual(issues,[]);
  console.log("Private artifacts journey passed");
} catch(e) {
  console.log("Alerts",await page.getByRole("alert").allTextContents());
  console.log("Buttons", (await page.getByRole("button").allTextContents()).slice(-14));
  throw e;
} finally {await browser.close();}
