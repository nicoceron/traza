/**
 * The service that charges, played by this computer. It follows the published behaviour of Polar,
 * with the products of every plan, and the bank can say no.
 */
import { createHmac, randomBytes, randomUUID } from "node:crypto";
import type { ServerResponse } from "node:http";
import { now } from "../support/clock.js";
import { json, listen, type Asked, type Json } from "../support/server.js";
import { page, token } from "./access.providers.js";

const VERSION = "2026-10";
const DAY = 86_400_000;
const secret = randomBytes(24);

type Every = "month" | "year";
export interface Product {
  id: string;
  name: string;
  /** In cents of a dollar. */
  amount: number;
  every: Every;
}

const product = (name: string, dollars: number, every: Every): Product => ({
  id: randomUUID(), name, amount: dollars * 100, every,
});

/** The only product that existed before there were plans. */
export const BEFORE = product("Traza", 99, "month");
/** Each plan, by the month and by the year. */
export const PRODUCTS = {
  "persona.month": product("Persona", 29, "month"),
  "persona.year": product("Persona", 290, "year"),
  "equipo.month": product("Equipo", 99, "month"),
  "equipo.year": product("Equipo", 990, "year"),
  "integracion.month": product("Integración", 299, "month"),
  "integracion.year": product("Integración", 2990, "year"),
};
const known = new Map([BEFORE, ...Object.values(PRODUCTS)].map((one) => [one.id, one]));

export const SELLER = {
  organization: randomUUID(),
  token: `polar_prueba_${token()}`,
  webhook: `whsec_${secret.toString("base64")}`,
};

/** How an installation learns where to charge and what each product gives. */
export const selling = (origin: string) => ({
  TRAZA_POLAR_ENVIRONMENT: "sandbox",
  TRAZA_POLAR_URL: `${origin}/v1/`,
  TRAZA_POLAR_ORGANIZATION: SELLER.organization,
  TRAZA_POLAR_TOKEN: SELLER.token,
  TRAZA_POLAR_WEBHOOK: SELLER.webhook,
  TRAZA_POLAR_PRODUCT: BEFORE.id,
  TRAZA_POLAR_PRODUCTS: Object.entries(PRODUCTS).map(([name, { id }]) => `${name}=${id}`).join(","),
});

interface Checkout {
  id: string;
  status: "open" | "confirmed" | "succeeded" | "expired";
  url: string;
  external_customer_id: string;
  organization_id: string;
  product_id: string;
  /** The only ones that this payment can still change to. */
  products: string[];
  amount: number;
  currency: string;
  success_url: string;
}

interface Subscription {
  id: string;
  status: string;
  customer: string;
  product: Product;
  start: Date;
  end: Date;
  late: Date | null;
  canceling: boolean;
  /** The product of the next period, when somebody changed it. */
  next: Product | null;
}

/** What to change of a notice before or after signing it. */
export interface Notice {
  id?: string;
  /** Seconds away from now. */
  away?: number;
  password?: Buffer;
  version?: string;
}

const after = (from: Date, every: Every) => new Date(from.getTime() + (every === "year" ? 365 : 30) * DAY);
const price = ({ name, amount, every }: Product) =>
  `${name}, US$ ${amount / 100} ${every === "year" ? "al año" : "al mes"}`;

export async function paymentService(notices: () => string) {
  const checkouts = new Map<string, Checkout>();
  const subscriptions = new Map<string, Subscription>();
  let answering = true;
  let charging = true;
  let solvent = true;

  /** Tells Traza that something changed, signed as the standard says. */
  async function tell(change: Notice = {}): Promise<number> {
    const last = [...subscriptions.values()].at(-1);
    const data = last ? { customer: { external_id: last.customer } } : {};
    const body = JSON.stringify({ type: "subscription.updated", data });
    const id = change.id ?? `aviso_${randomUUID()}`;
    const stamp = String(Math.floor(now().getTime() / 1000) + (change.away ?? 0));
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

  const written = (one: Subscription) => ({
    id: one.id,
    product_id: one.product.id,
    status: one.status,
    customer: { organization_id: SELLER.organization, external_id: one.customer, deleted_at: null },
    current_period_start: one.start.toISOString(),
    current_period_end: one.end.toISOString(),
    ends_at: one.canceling ? one.end.toISOString() : null,
    past_due_at: one.late?.toISOString() ?? null,
    recurring_interval: one.product.every,
    currency: "usd",
    cancel_at_period_end: one.canceling,
    pending_update: one.next ? { applies_at: one.end.toISOString(), product_id: one.next.id } : null,
  });

  /** Puts another product in a payment, if it was offered with it. */
  function choose(checkout: Checkout, id: string): boolean {
    const other = known.get(id);
    if (!other || !checkout.products.includes(id)) return false;
    checkout.product_id = id;
    checkout.amount = other.amount;
    return true;
  }

  /** What programs may change of a subscription, with the refusals that Polar documents. */
  function change(one: Subscription, wish: Json): number {
    if (one.status !== "active") return 403;
    if ("pending_update" in wish) one.next = null;
    if ("cancel_at_period_end" in wish) one.canceling = wish.cancel_at_period_end === true;
    if (!wish.product_id) return 200;
    const to = known.get(String(wish.product_id));
    if (!to) return 422;
    if (wish.proration_behavior === "next_period") {
      one.next = to;
      return 200;
    }
    if (!solvent) return 402;
    if (to.every !== one.product.every) [one.start, one.end] = [now(), after(now(), to.every)];
    [one.product, one.next] = [to, null];
    return 200;
  }

  /** The part that programs use. */
  function api({ method, url, headers, body }: Asked, response: ServerResponse) {
    const answer = (status: number, value: unknown) => json(response, status, value, { "polar-version": VERSION });
    if (!answering) return answer(503, { error: "Unavailable" });
    if (headers.authorization !== `Bearer ${SELLER.token}` || headers["polar-version"] !== VERSION) {
      return answer(401, { error: "Unauthorized" });
    }
    const [, kind, id = ""] = /^\/v1\/([a-z-]+)\/([^/]*)$/.exec(url.pathname) ?? [];
    const asked = `${method} ${kind}/${id ? "{id}" : ""}`;
    const mine = <T>(all: Iterable<T>, of: (one: T) => string) =>
      [...all].filter((one) => of(one) === url.searchParams.get("external_customer_id"));
    if (asked === "GET organizations/") {
      const capabilities = { checkout_payments: charging, subscription_renewals: charging };
      return answer(200, { items: [{ id: SELLER.organization, capabilities }] });
    }
    if (asked === "POST checkouts/") {
      const order = JSON.parse(body) as Json & { products: string[] };
      if (!order.products.every((one) => known.has(one))) return answer(422, { error: "ProductNotFound" });
      const checkout: Checkout = {
        id: randomUUID(),
        status: "open",
        url: "",
        external_customer_id: String(order.external_customer_id),
        organization_id: SELLER.organization,
        product_id: "",
        products: order.products,
        amount: 0,
        currency: "usd",
        success_url: String(order.success_url),
      };
      checkout.url = `${service.origin}/pagar/${checkout.id}`;
      choose(checkout, order.products[0]);
      checkouts.set(checkout.id, checkout);
      return answer(201, checkout);
    }
    if (asked === "GET checkouts/") return answer(200, { items: mine(checkouts.values(), (one) => one.external_customer_id) });
    const checkout = checkouts.get(id);
    if (asked === "GET checkouts/{id}") return answer(checkout ? 200 : 404, checkout ?? {});
    if (asked === "PATCH checkouts/{id}" && checkout) {
      const right = choose(checkout, String((JSON.parse(body) as Json).product_id));
      return answer(right ? 200 : 422, checkout);
    }
    if (asked === "GET subscriptions/") {
      return answer(200, { items: mine(subscriptions.values(), (one) => one.customer).map(written) });
    }
    const subscription = subscriptions.get(id);
    if (asked === "PATCH subscriptions/{id}" && subscription) {
      return answer(change(subscription, JSON.parse(body) as Json), written(subscription));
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
      const option = (one: string) => `<option value="${one}">${price(known.get(one)!)}</option>`;
      return page(
        response,
        "Pagar Traza",
        `<p>${price(known.get(checkout.product_id)!)}</p><form method="post">
          <label>Plan <select name="plan">${checkout.products.map(option).join("")}</select></label>
          <button>Pagar</button></form>`,
      );
    }
    if (checkout) {
      choose(checkout, new URLSearchParams(body).get("plan") ?? "");
      checkout.status = "succeeded";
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
      return this.subscribe(paid.external_customer_id, known.get(paid.product_id)!);
    },
    /** Someone has a subscription, and Polar tells Traza. */
    async subscribe(customer: string, to: Product) {
      const [id, start] = [randomUUID(), now()];
      const end = after(start, to.every);
      const one = { id, status: "active", customer, product: to, start, end, late: null, canceling: false, next: null };
      subscriptions.set(id, one);
      return tell();
    },
    /** Every subscription stops working, and nobody says so. */
    stop: (status = "canceled") =>
      subscriptions.forEach((one) => {
        one.status = status;
        one.late = status === "past_due" ? now() : null;
      }),
    resume: () => subscriptions.forEach((one) => Object.assign(one, { status: "active", late: null })),
    /** Days go by. What was going to end ends, and everything else starts another period. */
    pass(days: number) {
      const now = new Date();
      const earlier = (date: Date) => new Date(date.getTime() - days * DAY);
      for (const one of subscriptions.values()) {
        [one.start, one.end] = [earlier(one.start), earlier(one.end)];
        if (one.late) one.late = earlier(one.late);
        if (one.status !== "active" || one.end > now) continue;
        if (one.canceling) one.status = "canceled";
        else {
          [one.product, one.next] = [one.next ?? one.product, null];
          [one.start, one.end] = [one.end, after(one.end, one.product.every)];
        }
      }
    },
    answers: (yes: boolean) => (answering = yes),
    sells: (yes: boolean) => (charging = yes),
    /** Whether the bank accepts the next charge. */
    pays: (yes: boolean) => (solvent = yes),
  };
}
