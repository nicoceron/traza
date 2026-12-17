// Independent, anonymous browser tabs. A shared wall-clock barrier releases the UI
// submit buttons. No request injection, response stubs or visitor-IP overrides.
import { chromium, firefox } from "playwright";
import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import { appendFileSync, readFileSync, existsSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";

const indexed = process.env.TRAZA_INDEXED === "1";
const origin = process.env.TRAZA_QA_CONTAINER
  ? "http://127.0.0.1:3000"
  : indexed
    ? "http://127.0.0.1:31743"
    : "http://127.0.0.1:31742";
// Spread loopback clients across independent local forwards when the test
// workstation cannot accept the whole burst on a single listening socket.
// All forwards are to the same QA origin and share the same admission limits.
const forwards = process.env.TRAZA_QA_PORTS?.split(",").map(Number);
if (forwards)
  assert(
    indexed &&
      !process.env.TRAZA_QA_CONTAINER &&
      forwards.every((n) => Number.isInteger(n) && n >= 31743 && n <= 31749),
  );
const endpoint = indexed ? "/v1/buyer-preview" : "/v1/buyer-discovery";
const terms = readFileSync(new URL("fresh-searches.txt", import.meta.url), "utf8")
  .trim()
  .split(/[|\r\n]+/u);
const count = Number(process.env.TRAZA_VISITORS || 600);
const offset = Number(process.env.TRAZA_OFFSET || 0);
const year = Number(process.env.TRAZA_YEAR || 2025);
const path = process.env.TRAZA_JOURNAL;
assert(path && !existsSync(path), "Use a new journal");
assert(
  Number.isInteger(count) &&
    count > 0 &&
    Number.isInteger(offset) &&
    offset >= 0 &&
    count + offset <= 600,
);
assert.equal(
  new Set(terms.map((s) => s.toLowerCase().normalize("NFD").replace(/\p{M}/gu, ""))).size,
  600,
);
const datasets = { processes: "p6dx-8zbt", contracts: "jbjy-vk9h", plans: "9sue-ezhx" };
const journal = (row) => appendFileSync(path, JSON.stringify(row) + "\n", { mode: 0o600 });
const light = process.env.TRAZA_LIGHT !== "0";
assert(light || (!indexed && count <= 24));
const ids =
  process.env.TRAZA_IDS?.split(",").map(Number) ?? Array.from({ length: count }, (_, i) => i + offset);
assert(
  ids.length === count &&
    new Set(ids).size === count &&
    ids.every((i) => Number.isInteger(i) && i >= 0 && i < 600),
);
const grouped = light && process.env.TRAZA_ISOLATED !== "1";
const browser =
  light && process.env.TRAZA_BROWSER !== "firefox"
    ? await chromium.launch({ args: ["--renderer-process-limit=12"] })
    : await firefox.launch({
        firefoxUserPrefs: {
          "dom.ipc.processCount": 4,
          "dom.ipc.processCount.webIsolated": 4,
          "browser.tabs.unloadOnLowMemory": false,
        },
      });
// No cookies or storage are used by the public form. Share a browser profile
// across 50 tabs to keep Chromium's process count bounded on a small host.
const groups = grouped
  ? await Promise.all(
      Array.from({ length: Math.ceil(count / 50) }, () =>
        browser.newContext({ viewport: { width: 640, height: 720 } }),
      ),
    )
  : [];
const visitors = [];
let finished = 0;
const print = (...s) => console.log(new Date().toISOString(), ...s);
async function prepare(id, slot) {
  const page = grouped
    ? await groups[slot % groups.length].newPage()
    : await browser.newPage({ viewport: { width: 1024, height: 760 } });
  const term = terms[id],
    stage = Object.keys(datasets)[id % 3];
  const row = { id, term, stage, year, pending: 0, timeouts: 0, warmErrors: 0 };
  page.setDefaultTimeout(60_000);
  page.on("pageerror", (error) => {
    row.pageError = error.name;
  });
  let resolve;
  const done = new Promise((r) => {
    resolve = r;
  });
  page.on("requestfailed", (req) => {
    if (new URL(req.url()).searchParams.get("path") === endpoint) {
      row.transportError = req.failure()?.errorText;
      resolve(null);
    }
  });
  page.on("response", (response) => {
    if (new URL(response.url()).searchParams.get("path") !== endpoint) {
      if (response.status() >= 400 && response.status() !== 401) row.warmErrors++;
      return;
    }
    row.firstResponse ??= Date.now();
    if (response.status() === 202) {
      row.pending++;
      return;
    }
    if (!indexed && response.status() === 503 && !row.timeouts) {
      response
        .json()
        .then((body) => {
          if (body.error?.code === "BUYER_SOURCE_TIMEOUT") row.timeouts++;
          else resolve(response);
        })
        .catch(() => resolve(response));
      return;
    }
    resolve(response);
  });
  const entry = forwards ? "http://127.0.0.1:" + forwards[slot % forwards.length] : origin;
  await page.goto(entry + (light ? "/consulta.html" : "/customers"), { waitUntil: "domcontentloaded" });
  for (const [label, value] of light
    ? [
        ["Etapa de la fuente", stage],
        ["Año explícito", String(year)],
      ]
    : [
        ["Tipo de oferta", "goods"],
        ["Canal del comprador", "public_institutions"],
        ["Industria del comprador", "unknown"],
        ["Etapa de la fuente", stage],
        ["Año explícito", String(year)],
        ["Ubicación del comprador", "national"],
      ]) {
    await page.getByLabel(label).first().selectOption(value);
  }
  await page.getByLabel("Frase pública").first().fill(term);
  await page.getByRole("button", { name: "Consultar fuente pública" }).waitFor();
  visitors.push({ page, row, done });
}
async function arm({ page, row }, at) {
  await page.evaluate(
    ({ start, selector }) => {
      const submit = document.querySelector(selector);
      if (!submit || submit.disabled) throw new Error("Search button not ready");
      setTimeout(
        () => {
          window.searchStart = Date.now();
          submit.click();
        },
        Math.max(0, start - Date.now()),
      );
    },
    { start: at, selector: light ? (indexed ? "#indexed" : "#live") : ".buyer-submit button" },
  );
  row.barrier = at;
}
async function verify({ page, row, done }) {
  let timer;
  try {
    const response = await Promise.race([
      done,
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("queue deadline")), indexed ? 90_000 : 80 * 60_000);
      }),
    ]);
    row.received = Date.now();
    assert(response, "Browser request failed");
    row.status = response.status();
    const payload = await response.json();
    row.code = payload.error?.code;
    assert.equal(response.status(), 200);
    assert.match(response.headers()["cache-control"] || "", /no-store/);
    if (indexed) {
      const { version, stage, year: reported, term, dataset, rows, revision, indexed_at } = payload;
      assert.equal(version, "buyer-preview/1");
      assert.equal(stage, row.stage);
      assert.equal(reported, year);
      assert.equal(term, row.term);
      assert.equal(dataset, datasets[stage]);
      assert(!("snapshot" in payload || "cache_state" in payload));
      assert.match(revision, /^\d+$/);
      assert(Math.abs(Date.now() - Date.parse(indexed_at)) < 48 * 3600_000);
      assert(rows.length <= 10);
      assert.equal(new Set(rows.map((r) => r.source_row)).size, rows.length);
      const query = createHash("sha256")
        .update(JSON.stringify([stage, year, term]))
        .digest("hex");
      Object.assign(row, { mode: "indexed", query, revision, dataset, indexed_at, rows: rows.length });
      const panel = page.locator(".buyer-preview");
      await panel.waitFor();
      assert((await panel.innerText()).includes(revision));
      const rendered = await panel.locator("li").allTextContents();
      assert.equal(rendered.length, rows.length);
      for (const [i, r] of rows.entries()) {
        assert(r.description.toUpperCase().includes(term.toUpperCase()));
        assert(
          rendered[i].includes(r.buyer) &&
            rendered[i].includes(r.record) &&
            rendered[i].includes(r.description),
        );
      }
      if (!rows.length)
        await panel.getByText("Sin coincidencias en la vista previa", { exact: true }).waitFor();
    } else {
      const s = payload.snapshot;
      Object.assign(row, {
        cache: payload.cache_state,
        snapshot: s.snapshot_id,
        query: s.query_sha256,
        projection: s.projection_sha256,
        observed: s.observed_at,
        revision: s.source_revision,
        dataset: s.dataset_id,
        rows: s.rows.length,
      });
      assert.equal(row.cache, "fetched");
      assert.equal(s.scope.term, row.term);
      assert.equal(s.scope.stage, row.stage);
      assert.equal(s.scope.year, year);
      assert.equal(s.scope.order ?? null, row.stage === "plans" ? null : "recent");
      assert.equal(row.dataset, datasets[row.stage]);
      assert.equal(s.returned_count, row.rows);
      assert(row.rows <= 20);
      assert.match(row.query, /^[a-f0-9]{64}$/);
      assert.match(row.snapshot, /^bd-[a-f0-9]{64}$/);
      await page
        .locator(".buyer-results")
        .getByText(/^Consulta a la fuente/)
        .first()
        .waitFor();
      const list = page.locator(".buyer-list li");
      assert.equal(await list.count(), row.rows);
      if (row.rows) {
        const check = list.first().getByRole("checkbox");
        assert.equal(await check.getAttribute("aria-label"), "Seleccionar " + s.rows[0].record_id);
        await check.check();
        await page.getByRole("button", { name: /Descargar CSV · selección \(1\)/ }).waitFor();
      } else await page.getByText("Sin observaciones para este alcance", { exact: true }).waitFor();
    }
    assert(!row.pageError);
    row.ok = true;
  } catch (e) {
    row.ok = false;
    row.error = e.message.split("\n")[0].slice(0, 90);
  } finally {
    clearTimeout(timer);
    const start = await page.evaluate(() => window.searchStart).catch(() => null);
    if (!start || (!indexed && row.ok && Date.parse(row.observed) < start - 5000)) row.ok = false;
    row.started = start ? new Date(start).toISOString() : null;
    row.finished = new Date().toISOString();
    row.responseMs = row.received - start;
    row.elapsedMs = Date.parse(row.finished) - start;
    journal(row);
    finished++;
    if (!row.ok || finished % 20 === 0)
      print("finished", finished, row.id, row.code || row.error || "OK");
    if (!indexed) {
      if (grouped) await page.close();
      else await page.context().close();
    }
  }
}
try {
  const preparing = new Set();
  for (let i = 0; i < count; i++) {
    const visit = prepare(ids[i], i);
    preparing.add(visit);
    visit.then(
      () => preparing.delete(visit),
      () => {},
    );
    if (preparing.size >= 5) await Promise.race(preparing);
    if ((i + 1) % 20 === 0) print("prepared", visitors.length);
    await sleep(grouped ? 50 : light ? 135 : 570);
  }
  await Promise.all(preparing);
  assert.equal(visitors.length, count);
  assert.equal(new Set(visitors.map((v) => (grouped ? v.page : v.page.context()))).size, count);
  print("ready", count, "profiles", new Set(visitors.map((v) => v.page.context())).size);
  if (process.env.TRAZA_BARRIER_FILE) {
    while (!existsSync(process.env.TRAZA_BARRIER_FILE)) await sleep(500);
  }
  const at = process.env.TRAZA_BARRIER_FILE
    ? Number(readFileSync(process.env.TRAZA_BARRIER_FILE, "utf8"))
    : Date.now() + Math.max(6000, count * 40);
  assert(at > Date.now());
  await Promise.all(visitors.map((v) => arm(v, at)));
  assert(Date.now() < at, "Barrier missed");
  print("armed", count, at);
  await Promise.all(visitors.map(verify));
  const rows = visitors.map((v) => v.row);
  const spread =
    Math.max(...rows.map((r) => Date.parse(r.started))) -
    Math.min(...rows.map((r) => Date.parse(r.started)));
  print("verified", rows.filter((r) => r.ok).length, "click spread", spread);
  assert(rows.every((r) => r.ok));
  assert.equal(new Set(rows.map((r) => r.query)).size, count);
  if (!indexed) assert.equal(new Set(rows.map((r) => r.snapshot)).size, count);
  print(
    "all in flight before first final response",
    Math.max(...rows.map((r) => Date.parse(r.started))) < Math.min(...rows.map((r) => r.received)),
  );
} finally {
  await browser.close();
}
