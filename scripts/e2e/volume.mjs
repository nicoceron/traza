// Read-only production exercise. Real isolated Chrome contexts share one office IP.
import assert from "node:assert/strict";
import { setTimeout as pause } from "node:timers/promises";
import { chromium } from "playwright";

const live = process.argv.includes("--live-public");
const population = Number(process.env.TRAZA_VISITORS || 24);
const rounds = Number(process.env.TRAZA_ROUNDS || 25);
assert(Number.isInteger(population) && population > 0 && population <= 32);
assert(Number.isInteger(rounds) && rounds > 0 && rounds <= 40);
const spacing = Math.max(16000, Math.ceil(population * 60000 / 90));
const browser = await chromium.launch({channel: "chrome"});
const origin = live ? "https://traza.nicocerond.workers.dev" : "http://127.0.0.1:31742";
const samples = [], failures = [], visits = [];
const t0 = Date.now();
const print = data => console.log(JSON.stringify({at:new Date().toISOString(), ...data}));
function summarize(values) {
  const sorted = values.slice().sort((a,b)=>a-b);
  const q = p => sorted[Math.ceil(p*sorted.length)-1];
  return {n: sorted.length, median:q(.5), p95:q(.95), p99:q(.99), max:q(1)};
}
async function openVisitor(id) {
  const width = [375,414,820,1024,1366][id % 5];
  const page = await browser.newPage({viewport:{width,height:850}});
  page.setDefaultTimeout(30000);
  page.on("pageerror", e=>failures.push({id, type:e.name}));
  page.on("response", r=>{
    const route = new URL(r.url()).searchParams.get("path");
    if (r.status() >= 400 && !(r.status() === 401 && route === "/v1/auth/session"))
      failures.push({id,route,status:r.status()});
  });
  const field = label => page.getByLabel(label).first();
  const start = Date.now();
  await page.goto(origin+"/customers",{waitUntil:"domcontentloaded"});
  await field("Tipo de oferta").waitFor();
  visits.push(Date.now()-start);
  for(const [label,value] of [["Tipo de oferta","goods"],["Canal del comprador","public_institutions"],["Industria del comprador","unknown"],["Etapa de la fuente","processes"],["Año explícito","2026"],["Ubicación del comprador","national"]])
    await field(label).selectOption(value);
  return {page,field,id,width};
}
const stages = ["processes","contracts","plans"];
const terms = ["computadores","transporte","mantenimiento","alimentos","aseo","seguros","combustible","software","internet"];
async function prepare({field,id},round) {
  const position = (id+round)%stages.length;
  const stage = stages[position];
  await field("Etapa de la fuente").selectOption(stage);
  if(stage !== "plans") await field("Fechas y orden").selectOption("recent");
  // Introduce at most one new scope per wave after the opening three.
  // The other visitors rotate through previously requested public scopes.
  const newest = Math.min(terms.length-1, Math.floor((round+2-position)/3));
  const term = process.argv.includes("--mixed")
    ? terms[newest - Math.floor(id/3) % (newest+1)] : terms[0];
  await field("Frase pública").fill(term);
  return {stage,term};
}
async function search({page,id,width}, expected, round) {
  const start = Date.now();
  const [response] = await Promise.all([
    page.waitForResponse(r=>new URL(r.url()).searchParams.get("path")==="/v1/buyer-discovery",{timeout:60000}),
    page.getByRole("button",{name:/Consultar fuente pública/}).click(),
  ]);
  const headersMs = Date.now() - start;
  const data = await response.json().catch(()=>null);
  if(!response.ok()) {
    print({round,id,status:response.status(),code:data?.error?.code});
    return;
  }
  assert.match(response.headers()["cache-control"] ?? "", /no-store/);
  assert.equal(data.snapshot.scope.stage,expected.stage);
  assert.equal(data.snapshot.scope.term.toLowerCase(),expected.term);
  const rows = page.locator(".buyer-list li");
  await rows.first().waitFor();
  assert.equal(await rows.count(),data.snapshot.rows.length);
  const first = rows.first().getByRole("checkbox");
  await first.check();
  assert(await first.isChecked());
  await page.getByRole("button",{name:/Descargar CSV · selección \(1\)/}).waitFor();
  const elapsed = Date.now()-start;
  samples.push({round,id,width,stage:expected.stage,term:expected.term,cache:data.cache_state,headersMs,elapsed,rows:data.snapshot.rows.length});
}
try {
  const visitors = [];
  for(let offset=0;offset<population;offset+=6) {
    visitors.push(...await Promise.all(Array.from({length:Math.min(6,population-offset)},(_,i)=>openVisitor(offset+i))));
    if(failures.length) break;
  }
  print({visitors: visitors.length, formReadyMs:summarize(visits),failures});
  const start = Date.now();
  for(let round=0; round<rounds && !failures.length;round++) {
    const inputs = await Promise.all(visitors.map(v=>prepare(v,round)));
    const before = Date.now();
    const results = await Promise.allSettled(visitors.map((v,i)=>search(v,inputs[i],round)));
    results.forEach((r,id)=>{if(r.status==="rejected") failures.push({id,reason:r.reason.name,detail:r.reason.message.split("\n")[0].slice(0,90)});});
    const batch = samples.filter(v=>v.round===round);
    print({round,ms:summarize(batch.map(v=>v.elapsed)),fresh:batch.filter(v=>v.cache==="fetched").length,failures});
    if(!failures.length && round+1<rounds) await pause(Math.max(0, before+spacing-Date.now()));
  }
  print({summary:true,elapsedMs:Date.now()-t0,workMs:Date.now()-start,requests:samples.length,
    scopes:new Set(samples.map(s=>s.stage+"/"+s.term)).size,
    fetchedMs:summarize(samples.filter(s=>s.cache==="fetched").map(s=>s.elapsed)),
    reusedMs:summarize(samples.filter(s=>s.cache==="reused").map(s=>s.elapsed)),
    renderedRows:samples.reduce((n,v)=>n+v.rows,0),fetched:samples.filter(v=>v.cache==="fetched").length,
    headersMs:summarize(samples.map(v=>v.headersMs)),selectionMs:summarize(samples.map(v=>v.elapsed)),
    byStage:Object.fromEntries(stages.map(stage=>[stage,summarize(samples.filter(s=>s.stage===stage).map(v=>v.elapsed))])),failures});
  assert.deepEqual(failures,[]);
  assert.equal(samples.length,rounds*population);
} finally {await browser.close();}
