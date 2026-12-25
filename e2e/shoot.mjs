// Screenshots for design review: node shoot.mjs <base> <outdir> <width,...> <path> [path...]
import { chromium } from "@playwright/test";
const [base, out, widths, ...paths] = process.argv.slice(2);
const browser = await chromium.launch();
for (const width of widths.split(",").map(Number)) {
  const page = await browser.newPage({ viewport: { width, height: width < 600 ? 812 : 900 }, deviceScaleFactor: width < 600 ? 2 : 1 });
  page.on("console", (m) => m.type() === "error" && console.log("console:", m.text()));
  page.on("pageerror", (e) => console.log("error:", e.message));
  for (const path of paths) {
    const reply = await page.goto(base + path, { waitUntil: "networkidle" });
    const slug = path.replace(/[^a-z0-9]+/gi, "-").replace(/^-|-$/g, "") || "home";
    const name = `${slug.length > 80 ? `${slug.slice(0, 40)}-${slug.slice(-39)}` : slug}-${width}`;
    await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    console.log(reply.status(), name, wide > 0 ? `OVERFLOW ${wide}px` : "");
  }
  await page.close();
}
await browser.close();
