import { cp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { spawn } from "node:child_process";
import { productionConfig } from "./build-config.mjs";

const root = fileURLToPath(new URL(".", import.meta.url));
const dist = join(root, "dist");

const runtimeConfig = productionConfig();

await rm(dist, { recursive: true, force: true });
await new Promise((resolve, reject) => {
  const child = spawn("tsc", ["--project", join(root, "tsconfig.json")], { cwd: root, stdio: "inherit" });
  child.on("error", reject);
  child.on("exit", (code) => code === 0 ? resolve() : reject(new Error(`TSC_FAILED_${code}`)));
});
await mkdir(dist, { recursive: true });
await cp(join(root, "index.html"), join(dist, "index.html"));
await cp(join(root, "src", "styles.css"), join(dist, "web", "src", "styles.css"));
const browserClientIndexPath = join(dist, "web-contract", "client", "index.js");
const browserClientIndex = await readFile(browserClientIndexPath, "utf8");
if (/\brequire\s*\(|\bexports\./.test(browserClientIndex)) {
  throw new Error("CPDI_BROWSER_CLIENT_NOT_ESM");
}
const indexPath = join(dist, "index.html");
const index = (await readFile(indexPath, "utf8")).replace(
  "__CPDI_API_ORIGIN__",
  runtimeConfig.apiBaseUrl,
);
await writeFile(indexPath, index);
const configPath = join(dist, "web", "src", "config.js");
let config = await readFile(configPath, "utf8");
config = config.replace("__CPDI_API_BASE_URL__", runtimeConfig.apiBaseUrl);
config = config.replace("__CPDI_RELEASE_ID__", runtimeConfig.releaseId);
await writeFile(configPath, config);
console.log(`Built CPDI analyst console at ${dist}`);
