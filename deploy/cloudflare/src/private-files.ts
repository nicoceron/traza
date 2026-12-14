import { unzipSync } from "fflate";

const prefix = "private/v3/";
const pattern = /^private\/v3\/[0-9a-f]{32}-[0-9a-f]{64}$/;
const manifest = "state/files-v3.json";
const headers = { "Cache-Control": "private, no-store", "CDN-Cache-Control": "no-store" };

// Called only after the supervisor check. No list, public URL, overwrite or
// delete operation is exposed to the origin.
export async function privateFile(bucket: R2Bucket, request: Request, key: string) {
  if (!pattern.test(key)) return new Response(null, { status: 404, headers });
  if (request.method === "GET") {
    const file = await bucket.get(key);
    return file
      ? new Response(file.body, {headers: {...headers, "Content-Type":"application/octet-stream"}})
      : new Response(null, {status:404, headers});
  }
  if (request.method !== "PUT") return new Response(null, {status:405, headers});
  if (!request.body || request.headers.get("if-none-match") !== "*")
    return new Response(null, {status:428, headers});
  const saved = await bucket.put(key, request.body, {
    onlyIf: {etagDoesNotMatch:"*"}, sha256: key.slice(-64),
    httpMetadata: {contentType:"application/octet-stream"},
  });
  return saved
    ? new Response("OK", {headers:{...headers, ETag:saved.httpEtag}})
    : new Response(null, {status:412, headers});
}

async function references(source: R2ObjectBody, live: Set<string>) {
  // Inflate only the file index. Never unpack SQLite, credentials or legacy tarballs.
  if (source.size > 40 * 1024 ** 2) throw new Error("TRAZA_INDEX_REVIEW_REQUIRED");
  const bytes = new Uint8Array(await source.arrayBuffer());
  const seen = new Set<string>();
  const entries = unzipSync(bytes, {filter: (file) => {
    if (seen.has(file.name)) throw new Error("TRAZA_DUPLICATE_ENTRY");
    seen.add(file.name);
    return file.name === manifest && file.originalSize <= 16 * 1024 ** 2;
  }});
  if (!seen.has("state/app.sqlite") || !seen.has("state/runtime-secrets.json"))
    throw new Error("TRAZA_INCOMPLETE_SNAPSHOT");
  if (!seen.has(manifest) && seen.has("work/object-store.tar.gz") &&
      seen.has("work/tenant-documents.tar.gz") && seen.size === 5) return;
  const json = entries[manifest];
  if (!json || seen.size !== (seen.has("state/writer.json") ? 5 : 4)) throw new Error("TRAZA_BAD_MANIFEST");
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", json));
  const hex = Array.from(digest, b => b.toString(16).padStart(2,"0")).join("");
  if (new TextDecoder().decode(bytes.slice(-64)) !== hex) throw new Error("TRAZA_BAD_CHECKSUM");
  const refs = JSON.parse(new TextDecoder().decode(json));
  if (!refs || typeof refs !== "object" || Array.isArray(refs)) throw new Error("TRAZA_BAD_INDEX");
  for (const key of Object.values(refs)) {
    if (typeof key !== "string" || !pattern.test(key)) throw new Error("TRAZA_BAD_REFERENCE");
    live.add(key);
  }
}

// New publications always get fresh random keys. Retain every file referenced
// by the active snapshot OR any daily slot. Abort on an incomplete read.
export async function maintainFiles(bucket: R2Bucket, checkpoint: string, now: number) {
  const slots = Array.from({length:7}, (_,i) => "recovery/day-"+i+".zip");
  const versions = new Map<string,string|undefined>();
  const live = new Set<string>();
  for (const key of [checkpoint,...slots]) {
    const source = await bucket.get(key);
    if (!source && key === checkpoint) throw new Error("TRAZA_NO_CHECKPOINT");
    versions.set(key,source?.etag);
    if (source) await references(source,live);
  }
  const candidates: string[] = [];
  let cursor: string|undefined;
  let totalBytes = 0;
  do {
    const page = await bucket.list({prefix,cursor});
    for (const item of page.objects) {
      if (!pattern.test(item.key)) throw new Error("TRAZA_BAD_FILE_KEY");
      totalBytes += item.size;
      if (!live.delete(item.key) && item.uploaded.getTime() < now - 86400000)
        candidates.push(item.key);
    }
    cursor = page.truncated ? page.cursor : undefined;
  } while (cursor);
  if (live.size) throw new Error("TRAZA_MISSING_FILE");
  if (candidates.length) {
    for (const [key,version] of versions) {
      if ((await bucket.head(key))?.etag !== version) throw new Error("TRAZA_RETRY_MAINTENANCE");
    }
    for (let i=0;i<candidates.length;i+=500) await bucket.delete(candidates.slice(i,i+500));
  }
  await bucket.put("ops/files.json",JSON.stringify({checkedAt:now, totalBytes, removed:candidates.length}));
}
