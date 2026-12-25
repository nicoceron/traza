/**
 * The two outside services that a hosted installation talks to, played by this computer: the one
 * that says who people are and the one that charges. They follow the same published protocols, so
 * Traza runs exactly the code it runs in production, and they can also lie on purpose.
 */
import { createHash, createHmac, generateKeyPairSync, randomBytes, randomUUID, sign, type KeyObject } from "node:crypto";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

type Json = Record<string, unknown>;
type Handler = (request: Asked, response: ServerResponse) => unknown;

interface Asked {
  method: string;
  url: URL;
  headers: IncomingMessage["headers"];
  body: string;
}

const base64 = (value: string | Buffer) => Buffer.from(value).toString("base64url");
const token = () => randomBytes(24).toString("base64url");

async function listen(handler: Handler) {
  const server = createServer(async (request, response) => {
    let body = "";
    for await (const part of request) body += part;
    const url = new URL(request.url ?? "/", `http://${request.headers.host}`);
    try {
      await handler({ method: request.method ?? "GET", url, headers: request.headers, body }, response);
    } catch (error) {
      response.writeHead(500).end(String(error));
    }
  });
  await new Promise<void>((ready) => server.listen(0, "127.0.0.1", ready));
  const { port } = server.address() as AddressInfo;
  const close = () => {
    server.closeAllConnections();
    return new Promise((done) => server.close(done));
  };
  return { origin: `http://127.0.0.1:${port}`, close };
}

function json(response: ServerResponse, status: number, value: unknown, headers: Record<string, string> = {}) {
  response.writeHead(status, { "content-type": "application/json", ...headers }).end(JSON.stringify(value));
}

function page(response: ServerResponse, title: string, body: string) {
  response
    .writeHead(200, { "content-type": "text/html; charset=utf-8" })
    .end(`<!doctype html><html lang="es"><title>${title}</title><main><h1>${title}</h1>${body}</main></html>`);
}

const escape = (text: string) => text.replace(/[&<>"]/g, (sign) => `&#${sign.charCodeAt(0)};`);
const hidden = (fields: Record<string, string>) =>
  Object.entries(fields).map(([name, value]) => `<input type="hidden" name="${name}" value="${escape(value)}">`).join("");

/* Who people are ------------------------------------------------------------------------------ */

export const CLIENT = { id: "traza-prueba", secret: `secreto-${token()}` };

interface Key {
  kid: string;
  private: KeyObject;
  public: Json;
}

function newKey(kid: string): Key {
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  return { kid, private: privateKey, public: { ...publicKey.export({ format: "jwk" }), kid, use: "sig", alg: "RS256" } };
}

/** What a dishonest or broken provider would do with the next person. */
export interface Lie {
  /** Changes what the statement says before it is signed. */
  claims?: Json;
  /** Replaces the header and signs as `signer` says. */
  header?: Json;
  signer?: "another key" | "nobody" | "public key as password";
  /** Changes the statement after it was signed. */
  after?: Json;
  /** Changes the address people come back to. */
  back?: (address: URL) => void;
}

export async function signInService() {
  let key = newKey("primera");
  const stranger = newKey("primera");
  const codes = new Map<string, { claims: Json; redirect: string; challenge: string }>();
  let lie: Lie = {};
  let answering = true;

  /** Writes a statement about someone, or a forged one. */
  function statement(claims: Json): string {
    const header = { alg: "RS256", kid: key.kid, typ: "JWT", ...lie.header };
    const said = `${base64(JSON.stringify(header))}.${base64(JSON.stringify({ ...claims, ...lie.claims }))}`;
    const signature = () => {
      if (lie.signer === "nobody") return Buffer.alloc(0);
      if (lie.signer === "public key as password") {
        return createHmac("sha256", JSON.stringify(key.public)).update(said).digest();
      }
      return sign("sha256", Buffer.from(said), lie.signer === "another key" ? stranger.private : key.private);
    };
    const [head, body] = said.split(".");
    const shown = lie.after ? base64(JSON.stringify({ ...claims, ...lie.claims, ...lie.after })) : body;
    return `${head}.${shown}.${base64(signature())}`;
  }

  const service = await listen(({ method, url, headers, body }, response) => {
    if (!answering) return response.writeHead(503).end();
    const form = new URLSearchParams(body);
    const asked = `${method} ${url.pathname}`;
    if (asked === "GET /.well-known/openid-configuration") {
      return json(response, 200, {
        issuer: service.origin,
        authorization_endpoint: `${service.origin}/entrar`,
        token_endpoint: `${service.origin}/token`,
        jwks_uri: `${service.origin}/claves`,
        response_types_supported: ["code"],
        subject_types_supported: ["public"],
        id_token_signing_alg_values_supported: ["RS256"],
        token_endpoint_auth_methods_supported: ["client_secret_basic"],
        code_challenge_methods_supported: ["S256"],
        authorization_response_iss_parameter_supported: true,
      });
    }
    if (asked === "GET /claves") return json(response, 200, { keys: [{ kty: "EC", kid: "otra" }, key.public] });
    if (asked === "GET /entrar") {
      const sent = Object.fromEntries(url.searchParams);
      const right =
        sent.client_id === CLIENT.id && sent.response_type === "code" && sent.code_challenge_method === "S256" &&
        sent.scope === "openid email profile" && sent.state && sent.nonce && sent.code_challenge;
      if (!right) return page(response, "Solicitud incorrecta", "");
      return page(
        response,
        "Tu cuenta de prueba",
        `<form method="post">${hidden(sent)}
          <label>Correo de la cuenta <input name="email" required></label>
          <label>Nombre de la cuenta <input name="name"></label>
          <button>Seguir</button> <button name="cancel" value="1" formnovalidate>Cancelar</button></form>`,
      );
    }
    if (asked === "POST /entrar") {
      const back = new URL(form.get("redirect_uri") ?? "");
      back.searchParams.set("state", form.get("state") ?? "");
      back.searchParams.set("iss", service.origin);
      if (form.get("cancel")) back.searchParams.set("error", "access_denied");
      else {
        const now = Math.floor(Date.now() / 1000);
        const email = form.get("email") ?? "";
        const code = token();
        const claims = {
          iss: service.origin,
          aud: CLIENT.id,
          sub: createHash("sha256").update(email.toLowerCase()).digest("hex").slice(0, 21),
          email,
          email_verified: true,
          name: form.get("name") || undefined,
          nonce: form.get("nonce"),
          iat: now,
          exp: now + 3600,
        };
        codes.set(code, {
          claims,
          redirect: form.get("redirect_uri") ?? "",
          challenge: form.get("code_challenge") ?? "",
        });
        back.searchParams.set("code", code);
      }
      lie.back?.(back);
      return response.writeHead(303, { location: back.href }).end();
    }
    if (asked === "POST /token") {
      const code = codes.get(form.get("code") ?? "");
      codes.delete(form.get("code") ?? "");
      const basic = `Basic ${Buffer.from(`${CLIENT.id}:${CLIENT.secret}`).toString("base64")}`;
      const verifier = createHash("sha256").update(form.get("code_verifier") ?? "").digest("base64url");
      if (headers.authorization !== basic) return json(response, 401, { error: "invalid_client" });
      if (!code || form.get("redirect_uri") !== code.redirect || verifier !== code.challenge) {
        return json(response, 400, { error: "invalid_grant" });
      }
      return json(response, 200, { access_token: token(), token_type: "Bearer", id_token: statement(code.claims) });
    }
    return response.writeHead(404).end();
  });

  return {
    ...service,
    /** The provider keeps lying until told otherwise. */
    lie: (next: Lie) => (lie = next),
    honest: () => (lie = {}),
    answers: (yes: boolean) => (answering = yes),
    /** Providers change their keys from time to time. */
    changeKey: () => (key = newKey(`otra-${token()}`)),
  };
}

/* Who pays --------------------------------------------------------------------------------------- */

const VERSION = "2026-10";
const secret = randomBytes(24);

export const SELLER = {
  organization: randomUUID(),
  product: randomUUID(),
  token: `polar_prueba_${token()}`,
  webhook: `whsec_${secret.toString("base64")}`,
};

interface Checkout {
  id: string;
  status: "open" | "confirmed" | "succeeded" | "expired";
  url: string;
  external_customer_id: string;
  organization_id: string;
  product_id: string;
  amount: number;
  currency: string;
  success_url: string;
}

interface Subscription {
  id: string;
  status: string;
  customer: string;
  end: Date;
  canceling: boolean;
}

/** What to change of a notice before or after signing it. */
export interface Notice {
  id?: string;
  /** Seconds away from now. */
  away?: number;
  password?: Buffer;
  version?: string;
}

export async function paymentService(notices: () => string) {
  const checkouts = new Map<string, Checkout>();
  const subscriptions = new Map<string, Subscription>();
  const customers = new Set<string>();
  let answering = true;
  let selling = true;

  /** Tells Traza that something changed, signed as the standard says. */
  async function tell(change: Notice = {}): Promise<number> {
    const body = JSON.stringify({ type: "customer.state_changed", data: {} });
    const id = change.id ?? `aviso_${randomUUID()}`;
    const stamp = String(Math.floor(Date.now() / 1000) + (change.away ?? 0));
    const signature = createHmac("sha256", change.password ?? secret).update(`${id}.${stamp}.${body}`).digest("base64");
    const reply = await fetch(notices(), {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "webhook-id": id,
        "webhook-timestamp": stamp,
        "webhook-signature": `v1,${signature}`,
        "webhook-api-version": change.version ?? VERSION,
      },
      body,
    });
    return reply.status;
  }

  const state = (external: string) => ({
    id: randomUUID(),
    external_id: external,
    organization_id: SELLER.organization,
    deleted_at: null,
    active_subscriptions: [...subscriptions.values()]
      .filter((one) => one.customer === external && one.status !== "canceled")
      .map((one) => ({
        id: one.id,
        product_id: SELLER.product,
        status: one.status,
        current_period_end: one.end.toISOString(),
        ends_at: one.canceling ? one.end.toISOString() : null,
        cancel_at_period_end: one.canceling,
        recurring_interval: "month",
        currency: "usd",
      })),
  });

  /** The part that programs use. */
  function api({ method, url, headers, body }: Asked, response: ServerResponse) {
    const answer = (status: number, value: unknown) => json(response, status, value, { "polar-version": VERSION });
    if (!answering) return answer(503, { error: "Unavailable" });
    if (headers.authorization !== `Bearer ${SELLER.token}` || headers["polar-version"] !== VERSION) {
      return answer(401, { error: "Unauthorized" });
    }
    const asked = `${method} ${url.pathname.replace("/v1/", "")}`;
    const [, external] = /^GET customers\/external\/([^/]+)\/state$/.exec(asked) ?? [];
    if (external) return customers.has(external) ? answer(200, state(external)) : answer(404, { error: "NotFound" });
    if (asked === "GET organizations/") {
      const capabilities = { checkout_payments: selling, subscription_renewals: selling };
      return answer(200, { items: [{ id: SELLER.organization, capabilities }] });
    }
    if (asked === "POST checkouts/") {
      const order = JSON.parse(body) as Json & { products: string[] };
      const id = randomUUID();
      checkouts.set(id, {
        id,
        status: "open",
        url: `${service.origin}/pagar/${id}`,
        external_customer_id: String(order.external_customer_id),
        organization_id: SELLER.organization,
        product_id: order.products[0],
        amount: 9900,
        currency: "usd",
        success_url: String(order.success_url),
      });
      return answer(201, checkouts.get(id));
    }
    if (asked === "GET checkouts/") return answer(200, { items: [...checkouts.values()] });
    const [, checkout] = /^GET checkouts\/([^/]+)$/.exec(asked) ?? [];
    if (checkout) return answer(checkouts.has(checkout) ? 200 : 404, checkouts.get(checkout) ?? {});
    if (asked === "GET subscriptions/") {
      const customer = url.searchParams.get("external_customer_id");
      return answer(200, { items: [...subscriptions.values()].filter((one) => one.customer === customer) });
    }
    if (asked === "POST customer-sessions/") {
      const { external_customer_id, return_url } = JSON.parse(body) as Record<string, string>;
      const query = new URLSearchParams({ cliente: external_customer_id, volver: return_url });
      return answer(201, { customer_portal_url: `${service.origin}/portal?${query}` });
    }
    return answer(404, { error: "NotFound" });
  }

  const service = await listen(async (request, response) => {
    const { method, url, body } = request;
    if (url.pathname.startsWith("/v1/")) return api(request, response);
    const go = (address: string) => response.writeHead(303, { location: address }).end();
    const [, id] = /^\/pagar\/([^/]+)$/.exec(url.pathname) ?? [];
    const checkout = checkouts.get(id ?? "");
    if (checkout && method === "GET") {
      return page(response, "Pagar Traza", `<p>US$ 99 al mes</p><form method="post"><button>Pagar</button></form>`);
    }
    if (checkout) {
      checkout.status = "succeeded";
      customers.add(checkout.external_customer_id);
      return go(checkout.success_url);
    }
    if (url.pathname === "/portal") {
      const customer = url.searchParams.get("cliente") ?? "";
      const back = url.searchParams.get("volver") ?? "/";
      if (method === "GET") {
        return page(response, "Tus pagos", `<form method="post"><button>Cancelar la suscripción</button></form>`);
      }
      for (const one of subscriptions.values()) if (one.customer === customer) one.canceling = true;
      await tell();
      return go(back);
    }
    return response.writeHead(404).end(body);
  });

  return {
    ...service,
    tell,
    /** The bank approves the last payment and Polar tells Traza. */
    async approve() {
      const paid = [...checkouts.values()].filter((one) => one.status === "succeeded").at(-1);
      if (!paid) throw new Error("nobody has paid");
      const end = new Date(Date.now() + 30 * 86_400_000);
      const id = randomUUID();
      subscriptions.set(id, { id, status: "active", customer: paid.external_customer_id, end, canceling: false });
      return tell();
    },
    /** Every subscription stops working, and nobody says so. */
    stop: (status = "canceled") => subscriptions.forEach((one) => (one.status = status)),
    resume: () => subscriptions.forEach((one) => (one.status = "active")),
    answers: (yes: boolean) => (answering = yes),
    sells: (yes: boolean) => (selling = yes),
  };
}
