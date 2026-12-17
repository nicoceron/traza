// A fresh browser with no session. Stop at the Google sign-in screen.
import assert from "node:assert/strict";
import { performance } from "node:perf_hooks";
import { chromium } from "playwright";

const browser = await chromium.launch({ channel: "chrome" });
try {
  const page = await browser.newPage();
  const elapsed = () => Math.round(performance.now() - start);
  const request = path => page.waitForResponse(r =>
    new URL(r.url()).searchParams.get("path") === path, { timeout: 90000 });
  const ready = request("/health/ready");
  const plan = request("/v1/auth/plan");
  const start = performance.now();
  await page.goto("https://traza.nicocerond.workers.dev/suscripcion", {waitUntil: "commit"});
  const api = await ready;
  assert.equal(api.status(), 200);
  assert((await api.json()).ready);
  console.log("Ready from navigation", elapsed(), "ms");
  const offer = await plan;
  assert.equal(offer.status(), 200);
  const {enabled,payments,sandbox,price,currency,interval} = await offer.json();
  assert.deepEqual({enabled,payments,sandbox,price,currency,interval},
    {enabled:true,payments:true,sandbox:false,price:9900,currency:"usd",interval:"month"});
  await page.getByText("US$99",{exact:true}).first().waitFor();
  console.log("Production plan enabled at US$99 per organization monthly");
  const login = page.getByRole("button", { name: "Ya tengo una cuenta" });
  await login.waitFor();
  console.log("Sign-in available", elapsed(), "ms");
  assert(await page.getByText(/No hay una cuota diaria/).isVisible());
  assert(elapsed() < 10000, "First visit exceeded 10 seconds");
  if (process.argv.includes("--google")) {
    const auth = request("/v1/auth/login");
    await login.click();
    assert.equal((await auth).status(), 200);
    await page.waitForURL(url => url.hostname === "accounts.google.com", {waitUntil: "commit"});
    console.log("Reached Google sign-in");
  }
} finally {
  await browser.close();
}
