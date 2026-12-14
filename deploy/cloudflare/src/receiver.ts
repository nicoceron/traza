import type { Env } from "./index";
import { route } from "./continuity";

const bytes = (s: string) => new TextEncoder().encode(s);
const hex = (b: ArrayBuffer) => Array.from(new Uint8Array(b), x => x.toString(16).padStart(2, "0")).join("");
async function sign(key: Uint8Array | ArrayBuffer, message: string) {
  const hmac = await crypto.subtle.importKey("raw", key, {name: "HMAC", hash: "SHA-256"}, false, ["sign"]);
  return crypto.subtle.sign("HMAC", hmac, bytes(message));
}
const equal = (a: string, b: string) => a.length === b.length && crypto.subtle.timingSafeEqual(bytes(a), bytes(b));

export async function receive(env: Env, request: Request) {
  const reject = (status = 403) => new Response(null, {status});
  const h = (name: string) => request.headers.get(name) ?? "";
  const node = h("x-traza-node");
  const generation = h("x-traza-generation");
  const qa = node === "qa" && generation === "acceptance";
  const secret = qa ? env.TRAZA_RECEIVER_QA_KEY : env.TRAZA_RECEIVER_KEY;
  const id = h("webhook-id"), timestamp = h("webhook-timestamp");
  const channel = h("x-traza-channel"), signature = h("webhook-signature");
  const size = Number(h("content-length"));
  if (request.method !== "POST" || !secret || secret.length !== 64 ||
      h("content-type") !== "application/json" || !Number.isInteger(size) || size < 1 || size > 16384 ||
      !/^evt_[a-f0-9]{40}$/.test(id) || !/^[a-f0-9]{64}$/.test(channel) ||
      !/^\d{10}$/.test(timestamp) || Math.abs(Date.now()/1000 - Number(timestamp)) > 300 ||
      !/^v1,[a-zA-Z0-9+/]{43}=$/.test(signature) || !/^[a-f0-9]{64}$/.test(h("x-traza-proof")))
    return reject();
  const proof = await sign(bytes(secret), [node, generation, channel, id, timestamp, signature].join("."));
  if (!equal(hex(proof), h("x-traza-proof"))) return reject();
  const body = await request.text();
  const key = await sign(bytes(secret), "traza-sign:" + channel);
  const expected = await sign(key, [id, timestamp, body].join("."));
  if (!equal("v1," + btoa(String.fromCharCode(...new Uint8Array(expected))), signature)) return reject();
  const event = JSON.parse(body);
  if (!event?.data?.case_id || !["case.revision.changed","watch.change.detected"].includes(event.type))
    return reject(422);
  if (!qa) {
    const { role } = await route(env);
    if (role.active !== node || role.generation !== generation) return reject(503);
  }
  // No raw payload, case identifier, key or signature in the receipt store.
  const digest = hex(await crypto.subtle.digest("SHA-256", bytes(body)));
  const path = (qa ? "delivery/qa/" : "delivery/receipts/") + id + ".json";
  const stored = await env.TRAZA_STATE.put(path, JSON.stringify({id, digest, receivedAt: Date.now()}),
    {onlyIf: {etagDoesNotMatch: "*"}});
  if (!stored) {
    const prior = await env.TRAZA_STATE.get(path);
    if (!prior || (await prior.json<{digest: string}>()).digest !== digest) return reject(409);
  }
  return Response.json({ id, digest });
}
