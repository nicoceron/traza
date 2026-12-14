// Strict origin-facing R2 routes for immutable public evidence, opaque cache heads,
// versioned Supersociedades directory releases, and selective Parquet rollups.
//
// Called only after the supervisor token and active/standby continuity checks.
// Never exposes bucket listing, deletion, public URLs, or raw-NIT organization lookups.

const NO_STORE_HEADERS = {
  "Cache-Control": "private, no-store",
  "CDN-Cache-Control": "no-store",
};

const MAX_BLOB_BYTES = 24 * 1024 * 1024;
const MAX_MANIFEST_BYTES = 2 * 1024 * 1024;
const MAX_POINTER_BYTES = 256 * 1024;

const EVIDENCE_BLOB = /^evidence\/v1\/(?:buyer|contract|decision|procurement)\/blob\/([0-9a-f]{64})$/;
const EVIDENCE_MANIFEST =
  /^evidence\/v1\/(?:buyer|contract|decision|procurement)\/manifest\/([0-9a-f]{64})\.json$/;
const EVIDENCE_ID =
  /^evidence\/v1\/(?:buyer|contract|decision)\/id\/(?:(?:bd|cr)-)?[0-9a-f]{64}\.json$/;
const CACHE_HEAD = /^cache\/v1\/(?:buyer|decision|procurement)\/head\/[0-9a-f]{64}\.json$/;

const DIR_RELEASE_ARCHIVE = /^release\/v1\/6cat\/([0-9a-f]{64})\/directory\.sqlite\.gz$/;
const DIR_RELEASE_MANIFEST = /^release\/v1\/6cat\/[0-9a-f]{64}\/manifest\.json$/;
const DIR_RELEASE_CURRENT = /^release\/v1\/6cat\/current\.json$/;

const ROLLUP_PARQUET =
  /^rollup\/v1\/[a-z0-9][a-z0-9_-]{0,63}\/[a-z0-9._-]{1,64}\/([0-9a-f]{64})\.parquet$/;
const ROLLUP_MANIFEST = /^rollup\/v1\/[a-z0-9][a-z0-9_-]{0,63}\/[a-z0-9._-]{1,64}\/manifest\.json$/;
const ROLLUP_CURRENT = /^rollup\/v1\/[a-z0-9][a-z0-9_-]{0,63}\/current\.json$/;

type RoutePolicy = {
  kind: "immutable" | "conditional";
  sha256?: string;
  maxBytes: number;
  contentType: string;
};

function classifyKey(key: string): RoutePolicy | null {
  let match = EVIDENCE_BLOB.exec(key);
  if (match) {
    return {
      kind: "immutable",
      sha256: match[1],
      maxBytes: MAX_BLOB_BYTES,
      contentType: "application/octet-stream",
    };
  }
  match = EVIDENCE_MANIFEST.exec(key);
  if (match) {
    return {
      kind: "immutable",
      sha256: match[1],
      maxBytes: MAX_MANIFEST_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  if (EVIDENCE_ID.test(key)) {
    return {
      kind: "immutable",
      maxBytes: MAX_POINTER_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  if (CACHE_HEAD.test(key)) {
    return {
      kind: "conditional",
      maxBytes: MAX_POINTER_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  match = DIR_RELEASE_ARCHIVE.exec(key);
  if (match) {
    return {
      kind: "immutable",
      sha256: match[1],
      maxBytes: MAX_BLOB_BYTES,
      contentType: "application/gzip",
    };
  }
  if (DIR_RELEASE_MANIFEST.test(key)) {
    return {
      kind: "immutable",
      maxBytes: MAX_MANIFEST_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  if (DIR_RELEASE_CURRENT.test(key)) {
    return {
      kind: "conditional",
      maxBytes: MAX_POINTER_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  match = ROLLUP_PARQUET.exec(key);
  if (match) {
    return {
      kind: "immutable",
      sha256: match[1],
      maxBytes: MAX_BLOB_BYTES,
      contentType: "application/vnd.apache.parquet",
    };
  }
  if (ROLLUP_MANIFEST.test(key)) {
    return {
      kind: "immutable",
      maxBytes: MAX_MANIFEST_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  if (ROLLUP_CURRENT.test(key)) {
    return {
      kind: "conditional",
      maxBytes: MAX_POINTER_BYTES,
      contentType: "application/json; charset=utf-8",
    };
  }
  return null;
}

export function isPublicEvidenceKey(key: string): boolean {
  return classifyKey(key) !== null;
}

export function isStandbyReadableKey(key: string): boolean {
  return (
    DIR_RELEASE_ARCHIVE.test(key) ||
    DIR_RELEASE_MANIFEST.test(key) ||
    DIR_RELEASE_CURRENT.test(key) ||
    ROLLUP_PARQUET.test(key) ||
    ROLLUP_MANIFEST.test(key) ||
    ROLLUP_CURRENT.test(key)
  );
}

export async function publicEvidence(
  bucket: R2Bucket,
  request: Request,
  key: string,
): Promise<Response> {
  const policy = classifyKey(key);
  if (!policy) {
    return new Response(null, { status: 404, headers: NO_STORE_HEADERS });
  }
  if (request.method === "HEAD") {
    const meta = await bucket.head(key);
    if (!meta) return new Response(null, { status: 404, headers: NO_STORE_HEADERS });
    return new Response(null, {
      status: 200,
      headers: {
        ...NO_STORE_HEADERS,
        "Content-Type": meta.httpMetadata?.contentType ?? policy.contentType,
        "Content-Length": String(meta.size),
        ETag: meta.httpEtag,
      },
    });
  }
  if (request.method === "GET") {
    const obj = await bucket.get(key);
    if (!obj) return new Response(null, { status: 404, headers: NO_STORE_HEADERS });
    return new Response(obj.body, {
      status: 200,
      headers: {
        ...NO_STORE_HEADERS,
        "Content-Type": obj.httpMetadata?.contentType ?? policy.contentType,
        ETag: obj.httpEtag,
      },
    });
  }
  if (request.method !== "PUT") {
    return new Response(null, { status: 405, headers: NO_STORE_HEADERS });
  }
  if (!request.body) {
    return new Response("Missing body", { status: 400, headers: NO_STORE_HEADERS });
  }
  const declared = Number(request.headers.get("content-length"));
  if (!Number.isFinite(declared) || declared <= 0) {
    return new Response("Content-Length required", { status: 411, headers: NO_STORE_HEADERS });
  }
  if (declared > policy.maxBytes) {
    return new Response("Object too large", { status: 413, headers: NO_STORE_HEADERS });
  }
  const match = request.headers.get("if-match")?.replace(/^"|"$/g, "");
  const noneMatch = request.headers.get("if-none-match");
  let onlyIf: R2Conditional;
  if (policy.kind === "immutable") {
    if (noneMatch !== "*") {
      return new Response("Create-only precondition required", {
        status: 428,
        headers: NO_STORE_HEADERS,
      });
    }
    onlyIf = { etagDoesNotMatch: "*" };
  } else {
    if (!match && noneMatch !== "*") {
      return new Response("Conditional precondition required", {
        status: 428,
        headers: NO_STORE_HEADERS,
      });
    }
    onlyIf = match ? { etagMatches: match } : { etagDoesNotMatch: "*" };
  }
  const putOptions: R2PutOptions = {
    onlyIf,
    httpMetadata: {
      contentType: request.headers.get("Content-Type") ?? policy.contentType,
    },
  };
  if (policy.sha256) {
    putOptions.sha256 = policy.sha256;
  }
  try {
    const saved = await bucket.put(key, request.body, putOptions);
    if (!saved) {
      return new Response("Precondition failed", { status: 412, headers: NO_STORE_HEADERS });
    }
    return new Response("OK", {
      status: 200,
      headers: { ...NO_STORE_HEADERS, ETag: saved.httpEtag },
    });
  } catch {
    return new Response("Integrity or write failure", { status: 400, headers: NO_STORE_HEADERS });
  }
}
