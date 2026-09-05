import { copyFile, readFile, rm, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "vite";
import tailwindcss from "@tailwindcss/vite";
import { productionConfig } from "./build-config.mjs";

const root = fileURLToPath(new URL(".", import.meta.url));
const dist = join(root, "dist");

const runtimeConfig = productionConfig();

await rm(dist, { recursive: true, force: true });
await build({
  root,
  plugins: [tailwindcss()],
  resolve: { alias: { "@": join(root, "src") } },
  define: {
    __CPDI_API_BASE_URL__: JSON.stringify(runtimeConfig.apiBaseUrl),
    __CPDI_RELEASE_ID__: JSON.stringify(runtimeConfig.releaseId),
  },
  build: {
    outDir: dist,
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
});
const indexPath = join(dist, "index.html");
const index = (await readFile(indexPath, "utf8")).replace(
  "__CPDI_API_ORIGIN__",
  runtimeConfig.apiBaseUrl,
);
await writeFile(indexPath, index);
await copyFile(join(root, "src/components/ui/LICENSE"), join(dist, "shadcn-ui-LICENSE.txt"));
console.log(`Built CPDI analyst console at ${dist}`);
