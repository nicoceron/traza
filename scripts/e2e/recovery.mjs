// During a controlled switch, reload the public purchase screen as a visitor.
import { chromium } from "playwright";
import assert from "node:assert/strict";

const browser = await chromium.launch({ channel: "chrome" });
try {
  const page = await browser.newPage();
  page.on("response", response => {
    const path = new URL(response.url()).searchParams.get("path");
    if (["/v1/auth/config", "/v1/auth/plan", "/v1/auth/session"].includes(path))
      console.log(new Date().toISOString(), path, response.status());
  });
  const deadline = Date.now() + 240000;
  const login = page.getByRole("button", { name: "Ya tengo una cuenta" });
  let recovered = false;
  while (Date.now() < deadline) {
    const ready = page.waitForResponse(r =>
      new URL(r.url()).searchParams.get("path") === "/health/ready", { timeout: 39000 }
    ).catch(() => null);
    await page.goto("https://traza.nicocerond.workers.dev/suscripcion", { waitUntil: "commit" });
    const result = await ready;
    console.log(new Date().toISOString(), "readiness", result?.status() ?? "no response");
    if (result?.ok() && (await result.json()).ready) {
      await login.waitFor({ timeout: 10000 });
      await login.click();
      await page.waitForURL(url => url.hostname === "accounts.google.com", { timeout: 30000 });
      console.log(new Date().toISOString(), "Google sign-in available");
      recovered = true;
      break;
    }
    await page.waitForTimeout(750);
  }
  assert(recovered, "No recovery observed before deadline");
} finally {
  await browser.close();
}
