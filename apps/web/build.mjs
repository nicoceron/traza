import { createHash } from "node:crypto";
import { copyFile, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { gunzipSync } from "node:zlib";
import { build } from "vite";
import tailwindcss from "@tailwindcss/vite";
import { productionConfig } from "./build-config.mjs";

const root = fileURLToPath(new URL(".", import.meta.url));
const dist = join(root, "dist");
const geographyDir = resolve(root, "../../releases/native_stack_r1/data/geography");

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
    rollupOptions: { input: [join(root, "index.html"), join(root, "consulta.html")] },
    emptyOutDir: true,
    sourcemap: false,
    target: "es2022",
  },
});
const indexPath = join(dist, "index.html");
const apiHost = new URL(runtimeConfig.apiBaseUrl).hostname;
const cspApiOrigin = apiHost.endsWith(".internal") ? "" : ` ${runtimeConfig.apiBaseUrl}`;
const index = (await readFile(indexPath, "utf8")).replace(
  " __CPDI_API_ORIGIN__",
  cspApiOrigin,
);
await writeFile(indexPath, index);
await copyFile(join(root, "src/components/ui/LICENSE"), join(dist, "shadcn-ui-LICENSE.txt"));

// Pre-extract and hash-verify the 33-department GeoJSON into static ASSETS so
// Cloudflare serves it directly from the edge without hitting the origin tunnel.
const boundaryManifest = JSON.parse(
  await readFile(join(geographyDir, "colombia-departments-igac-2024.manifest.json"), "utf8"),
);
const boundaryGz = await readFile(join(geographyDir, boundaryManifest.artifact));
if (createHash("sha256").update(boundaryGz).digest("hex") !== boundaryManifest.compressed_sha256) {
  throw new Error("BUNDLED_BOUNDARY_HASH_MISMATCH");
}
const boundaryRaw = gunzipSync(boundaryGz);
if (createHash("sha256").update(boundaryRaw).digest("hex") !== boundaryManifest.uncompressed_sha256) {
  throw new Error("BUNDLED_BOUNDARY_PAYLOAD_HASH_MISMATCH");
}
await mkdir(join(dist, "data"), { recursive: true });
await writeFile(join(dist, "data", "colombia-departments-igac-2024.geojson"), boundaryRaw);
console.log(`Built CPDI analyst console at ${dist}`);
