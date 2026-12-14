// Two independent, read-only visitors. Explicit production opt-in, bounded load.
import assert from "node:assert/strict";
import { setTimeout as pause } from "node:timers/promises";
import { chromium } from "playwright";

const base = process.argv.includes("--live-public")
  ? "https://traza.nicocerond.workers.dev"
  : "http://127.0.0.1:31742";
const browser = await chromium.launch({channel: "chrome"});
const durations = {offer: [], search: []};
const failures = [];
const started = Date.now();
try {
  const visitors = await Promise.all([375,1366].map(async width => {
    const page = await browser.newPage({viewport:{width,height:850}});
    page.setDefaultTimeout(15000);
    page.on("pageerror", e => failures.push([width, e.name]));
    page.on("response", r => {
      const route = new URL(r.url()).searchParams.get("path");
      if (r.status() >= 400 && !(r.status() === 401 && route === "/v1/auth/session"))
        failures.push([width,route,r.status()]);
    });
    return page;
  }));
  for (let round=0; round<30; round++) {
    const tick=Date.now();
    await Promise.all(visitors.map(async (page,i) => {
      const offer = (round+i)%2 === 0;
      const start=Date.now();
      await page.goto(base+(offer?"/suscripcion":"/customers"), {waitUntil:"domcontentloaded"});
      if (offer) {
        await page.getByRole("button",{name:"Ya tengo una cuenta"}).waitFor();
        await page.getByText("US$99",{exact:true}).waitFor();
        assert(await page.getByRole("button",{name:/Crear mi espacio/}).isDisabled());
        durations.offer.push(Date.now()-start);
      } else {
        for (const [label,value] of [["Tipo de oferta","goods"],["Canal del comprador","public_institutions"],["Industria del comprador","unknown"],["Etapa de la fuente","processes"],["Año explícito","2026"],["Ubicación del comprador","national"]])
          await page.getByLabel(label).first().selectOption(value);
        await page.getByLabel("Frase pública").fill("computadores");
        await page.getByRole("button",{name:/Consultar fuente pública/}).click();
        const rows = page.locator(".buyer-list li");
        await rows.first().waitFor({timeout:65000});
        assert.equal(await rows.count(),20);
        await rows.first().getByRole("checkbox").check();
        durations.search.push(Date.now()-start);
      }
    }));
    assert.deepEqual(failures, []);
    console.log("round",round+1,"offer",durations.offer.at(-1),"search",durations.search.at(-1));
    if(round<29) await pause(Math.max(0, tick+15000-Date.now()));
  }
  console.log("elapsed seconds", Math.round((Date.now()-started)/1000));
  for (const [step,list] of Object.entries(durations)) {
    list.sort((a,b) => a-b);
    console.log(step,list.length,"median",list[14],"p95",list[28],"max",list[29]);
  }
} finally {
  await browser.close();
}
