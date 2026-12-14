import type { Env } from "./index";
import { isStandbyReadableKey } from "./public-evidence";

type Host = "thinker" | "pegasus";
type Role = {
  active: Host;
  generation: string;
  parent?: string;
  since: number;
  failures: number;
  checked: number;
  reason: "initial" | "operator" | "unavailable";
};
const key = "ops/route.json";
const peer = (active: Host): Host => active === "thinker" ? "pegasus" : "thinker";
export const originFor = (env: Env, host: Host) => host === "thinker" ? env.TRAZA_ORIGIN : env.TRAZA_STANDBY;
export async function route(env: Env) {
  const obj = await env.TRAZA_STATE.get(key);
  if (!obj) throw new Error("TRAZA_ROLE_MISSING");
  const role = await obj.json<Role>();
  if (!["thinker","pegasus"].includes(role.active) || !role.generation || !Number.isInteger(role.since))
    throw new Error("TRAZA_ROLE_INVALID");
  return { role, etag: obj.etag };
}
type Current = Awaited<ReturnType<typeof route>>;
async function save(env: Env, state: Current, role: Role) {
  return env.TRAZA_STATE.put(key, JSON.stringify(role), { onlyIf: { etagMatches: state.etag } });
}
async function ready(env: Env, host: Host, generation: string) {
  const stamp = await env.TRAZA_STATE.head("ops/ready-" + host);
  return !!stamp && stamp.customMetadata?.generation === generation && Date.now() - stamp.uploaded.getTime() < (stamp.customMetadata?.warm ? 30000 : 120000);
}
async function promote(env: Env, state: Current, reason: "operator" | "unavailable") {
  const active = peer(state.role.active);
  if (!await ready(env, active, state.role.generation)) return null;
  const role = { active, parent: state.role.generation, generation: crypto.randomUUID(), since: Date.now(), failures: 0,
    reason, checked: state.role.checked };
  if (!await save(env, state, role)) return null;
  await env.TRAZA_STATE.put("ops/switch-" + role.generation + ".json", JSON.stringify(role));
  return role;
}
// Only a supervisor that has finished loading its application sends pulses.
// A lost promotion reply can be reconciled by the same parent generation.
export async function pulse(env: Env, request: Request, state: Current,
    probe: (origin: Fetcher) => Promise<void>): Promise<Response> {
  const host = request.headers.get("X-Traza-Node");
  const generation = request.headers.get("X-Traza-Generation");
  const { role } = state;
  if (request.method !== "POST" || !generation || (host !== "thinker" && host !== "pegasus"))
    return new Response(null, {status: 409});
  if (role.active === host || generation !== role.generation)
    return Response.json(role);

  const stamp = await env.TRAZA_STATE.head("ops/ready-" + host);
  const now = Date.now();
  if (!stamp || !stamp.customMetadata?.warm || stamp.customMetadata.generation !== generation ||
      now - stamp.uploaded.getTime() >= 15000) {
    await env.TRAZA_STATE.put("ops/ready-" + host, generation, {customMetadata: {generation, warm: "1"}});
  }

  // Peer assertions alone never trigger election. Probe through the private VPC.
  const healthy = await probe(originFor(env, role.active)).then(() => true, () => false);
  if (healthy && !role.failures) return Response.json(role);
  await assess(env, state, healthy, now, true);
  return Response.json((await route(env)).role);
}

export async function control(env: Env, request: Request, key: string, state: Current) {
  const host = request.headers.get("X-Traza-Node");
  const generation = request.headers.get("X-Traza-Generation");
  if (key === "role" && request.method === "GET") {
    const stamp = await env.TRAZA_STATE.head("ops/ready-" + peer(state.role.active));
    const prepared = stamp?.customMetadata?.generation === state.role.generation &&
      stamp.customMetadata.warm === "1" && Date.now() - stamp.uploaded.getTime() < 30000;
    return Response.json({ ...state.role, peerReady: await ready(env, peer(state.role.active), state.role.generation), prepared });
  }
  if (key === "ready" && request.method === "POST" && (host === "thinker" || host === "pegasus")
      && generation === state.role.generation && host !== state.role.active) {
    await env.TRAZA_STATE.put("ops/ready-" + host, generation, { customMetadata: { generation } });
    return new Response(null, {status: 204});
  }
  if (host === peer(state.role.active) && generation === state.role.generation &&
      (request.method === "GET" || request.method === "HEAD") &&
      request.headers.get("X-Traza-Prepare") === "1" &&
      (key === "state/checkpoint-v2.zip" || key.startsWith("private/v3/") || isStandbyReadableKey(key))) {
    // The underlying GET handlers still enforce the exact key and never list.
    return null;
  }
  if (host !== state.role.active || generation !== state.role.generation)
    return new Response(null, {status: 409});
  if (key === "promote" && request.method === "POST") {
    const role = await promote(env, state, "operator");
    return role ? Response.json(role) : new Response(null, {status: 409});
  }
  return null;
}

export async function assess(env: Env, state: Current, ok: boolean, now: number, warm = false) {
  const { role } = state;
  const peerReady = await ready(env, peer(role.active), role.generation);
  // Cron and standby pulses can coincide. Never count two failures in one window.
  if (now <= Math.max(role.checked, role.since) || (!ok && now - role.checked < (warm ? 1000 : 40000)))
    return { active: role.active, peerReady };
  const failures = ok ? 0 : (now - role.checked <= (warm ? 15000 : 150000) ? role.failures : 0) + 1;
  if (failures >= 2 && peerReady && now - role.since >= (warm ? 30000 : 300000)) {
    const promoted = await promote(env, state, "unavailable");
    if (promoted) return { active: promoted.active, peerReady: false, previous: role.active };
  }
  if (failures || role.failures) await save(env, state, { ...role, failures, checked: now });
  return { active: role.active, peerReady };
}
