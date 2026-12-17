// Distinct public phrases on the real search screen. Never invalidate a customer cache.
import assert from "node:assert/strict";
import { appendFileSync, existsSync, readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { chromium } from "playwright";

const live = process.argv.includes("--live-public");
const origin = live ? "https://traza.nicocerond.workers.dev" : "http://127.0.0.1:31742";
const output = process.env.TRAZA_JOURNAL;
assert(output, "Set TRAZA_JOURNAL to a new JSONL file or use --resume with the same file");
const year = Number(process.env.TRAZA_YEAR || 2025);
const count = Number(process.env.TRAZA_COUNT || 600);
// Match the public reader's two source connections by default. More visitors
// exercise queue contention, especially for long procurement-plan scans.
const parallel = Number(process.env.TRAZA_VISITORS || 2);
assert(Number.isInteger(count) && count > 0 && count <= 600);
assert(Number.isInteger(parallel) && parallel > 0 && parallel <= 6);
const terms = readFileSync(new URL("fresh-searches.txt", import.meta.url), "utf8").trim().split(/[|\r\n]+/u);
const datasets = {processes:"p6dx-8zbt", contracts:"jbjy-vk9h", plans:"9sue-ezhx"};
const normalize = s => s.trim().toLocaleLowerCase("es").normalize("NFD").replace(/\p{M}/gu,"");
assert.equal(terms.length,600);
assert.equal(new Set(terms.map(normalize)).size,600);
const cases = terms.slice(0,count).map((term,id)=>({
  id,term,stage:Object.keys(datasets)[id % 3],year,origin
}));
const prior = existsSync(output) ? readFileSync(output,"utf8").trim().split("\n").filter(Boolean).map(JSON.parse) : [];
assert(!prior.length || process.argv.includes("--resume"), "Refusing to mix runs");
const completed = new Map(), attempts = new Map(), queries = new Set(), snapshots = new Set();
const started = Date.now();
let stopped = false;
const journal = row => appendFileSync(output,JSON.stringify(row)+"\n",{mode:0o600});
function account(row) {
  const item=cases[row.id];
  for(const k of Object.keys(item)) assert.equal(row[k],item[k]);
  attempts.set(item.id,row);
  if(!row.ok) return;
  assert.equal(row.cache,"fetched");
  assert(!completed.has(item.id) && !queries.has(row.query) && !snapshots.has(row.snapshot),"Repeated evidence");
  queries.add(row.query);
  snapshots.add(row.snapshot);
  completed.set(item.id,row);
}
prior.forEach(account);
const work=cases.filter(c=>!completed.has(c.id)).sort((a,b)=>Number(attempts.has(a.id))-Number(attempts.has(b.id)));
assert(work.length,"All searches already verified");
const browser=await chromium.launch({channel:process.env.TRAZA_BROWSER === "chromium" ? "chromium" : "chrome"});
let errorsInARow=0;
async function visitor(index) {
  const page=await browser.newPage({viewport:{width:[390,820,1024,1366,414,1280][index],height:860}});
  page.setDefaultTimeout(15000);
  const field = label => page.getByLabel(label).first();
  page.on("pageerror", e=>{console.error("Page error",index,e.name);stopped=true;});
  await page.goto(origin+"/customers",{waitUntil:"domcontentloaded"});
  for(const [label,value] of [["Tipo de oferta","goods"],["Canal del comprador","public_institutions"],["Industria del comprador","unknown"],["Etapa de la fuente","processes"],["Año explícito",String(year)],["Ubicación del comprador","national"]])
    await field(label).selectOption(value);
  while(!stopped && work.length) {
    const item=work.shift();
    const previous=attempts.get(item.id);
    if(previous) {
      assert(previous.retryable,"Do not retry a cached or ambiguous result");
      await sleep(Math.max(0,Date.parse(previous.finished)+Math.max(65000,previous.retryMs||0)-Date.now()));
    }
    if(stopped) break;
    const {term,stage}=item;
    await field("Etapa de la fuente").selectOption(stage);
    if(stage!=="plans") await field("Fechas y orden").selectOption("recent");
    await field("Frase pública").fill(term);
    const begin=Date.now();
    const record={...item,visitor:index,started:new Date(begin).toISOString(),attempt:1+(previous?.attempt||0)};
    try {
      const [response]=await Promise.all([
        page.waitForResponse(r=>new URL(r.url()).searchParams.get("path")==="/v1/buyer-discovery",{timeout:65000}),
        page.getByRole("button",{name:/Consultar fuente pública/}).click()
      ]);
      record.status=response.status();
      const payload=await response.json().catch(()=>null);
      record.responseMs=Date.now()-begin;
      if (!response.ok()) {
        record.code=payload?.error?.code || "HTTP_ERROR";
        record.cause=payload?.error?.details?.cause_code;
        const retry=response.headers()["retry-after"];
        record.retryMs=!retry ? 0 : /^\d+$/.test(retry)
          ? Number(retry)*1000 : Math.max(0,Date.parse(retry)-Date.now());
        assert(Number.isFinite(record.retryMs),"Invalid retry-after");
        record.retryable=[429,502,503,504].includes(record.status) && !/QUARANTINE|SCHEMA|INTEGRITY/.test(record.code);
        if(!record.retryable || ++errorsInARow>=3 || record.status===429) stopped=true;
      } else {
        const {snapshot:s,cache_state:cache}=payload;
        Object.assign(record,{cache,query:s.query_sha256,snapshot:s.snapshot_id,observed:s.observed_at,
          dataset:s.dataset_id,revision:s.source_revision,projection:s.projection_sha256,rows:s.rows.length});
        assert.equal(cache,"fetched","Previously served result");
        assert.match(response.headers()["cache-control"]||"",/no-store/);
        assert.equal(s.scope.term,term);
        assert.equal(s.scope.year,year);
        assert.equal(s.scope.stage,stage);
        assert.equal(s.scope.order??null,stage==="plans"?null:"recent");
        assert.equal(s.dataset_id,datasets[stage]);
        assert.equal(s.returned_count,s.rows.length);
        assert(s.rows.length<=20);
        assert.match(s.query_sha256,/^[a-f0-9]{64}$/);
        assert.match(s.snapshot_id,/^bd-[a-f0-9]{64}$/);
        assert(Date.parse(s.observed_at)>=begin-5000 && Date.parse(s.observed_at)<=Date.now()+5000);
        await page.locator(".buyer-results").getByText(/^Consulta a la fuente/).first().waitFor();
        const rows=page.locator(".buyer-list li");
        assert.equal(await rows.count(),s.rows.length);
        if(s.rows.length) {
          const check=rows.first().getByRole("checkbox");
          assert.equal(await check.getAttribute("aria-label"),"Seleccionar "+s.rows[0].record_id);
          await check.check();
          await page.getByRole("button",{name:/Descargar CSV · selección \(1\)/}).waitFor();
        } else {
          await page.getByText("Sin observaciones para este alcance",{exact:true}).waitFor();
        }
        record.ok=true;
        errorsInARow=0;
      }
    } catch(error) {
      record.code=error.name;
      record.ok=false;
      stopped=true;
      console.error("Verification stopped",item.id,error.message.split("\n")[0].slice(0,125));
    }
    record.ok=!!record.ok;
    record.finished=new Date().toISOString();
    record.elapsedMs=Date.now()-begin;
    account(record);
    journal(record);
    if(!record.ok || completed.size%25===0) console.log(record.finished,completed.size,"verified",record.id,record.code??"OK",record.cause??"");
  }
}
try {
  const runs=await Promise.allSettled(Array.from({length:Math.min(parallel,work.length)},(_,i)=>visitor(i).catch(err=>{stopped=true;throw err;})));
  for(const r of runs) if(r.status==="rejected") throw r.reason;
  console.log(JSON.stringify({verified:completed.size,distinctQueries:queries.size,distinctSnapshots:snapshots.size,
    elapsedMs:Date.now()-started,rows:[...completed.values()].reduce((sum,r)=>sum+r.rows,0),empty:[...completed.values()].filter(r=>!r.rows).length}));
  assert(!stopped && completed.size===count,"Incomplete fresh search run. Inspect journal.");
} finally {await browser.close();}
