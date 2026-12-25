/** Traza as another program sees it: every answer is compared with the published contract. */
import { expect, type APIRequestContext } from "@playwright/test";
import { departs, operations } from "../support/contract.js";
import { unique } from "./reports.js";

type Sent = { body?: unknown; key?: string; status?: number };
export type Call = <T = Record<string, unknown>>(id: string, fields?: Record<string, string | number | boolean>, sent?: Sent) => Promise<T>;

/** A key that nobody else uses, so an order counts once however many times it is sent. */
export const fresh = (): string => unique("integracion").replace(" ", "-");

/** Calls operations by the name that the contract gives them. What is not in the path goes in the query. */
export function integration(request: APIRequestContext): Call {
  return async <T>(id: string, fields: Record<string, string | number | boolean> = {}, { body, key = fresh(), status }: Sent = {}) => {
    const operation = operations.find((operation) => operation.operationId === id);
    if (!operation) throw new Error(`${id} is not in the contract`);
    let path = operation.path;
    const query = new URLSearchParams();
    for (const [name, value] of Object.entries(fields)) {
      if (path.includes(`{${name}}`)) path = path.replace(`{${name}}`, encodeURIComponent(value));
      else query.set(name, String(value));
    }
    const reply = await request.fetch(query.size ? `${path}?${query}` : path, {
      method: operation.method,
      headers: operation.method === "GET" ? {} : { "Idempotency-Key": key },
      ...(body === undefined ? {} : { data: body }),
    });
    const text = await reply.text();
    expect(reply.status(), `${id}: ${text}`).toBe(status ?? ("201" in operation.responses ? 201 : 200));
    const answer: unknown = reply.headers()["content-type"]?.includes("json") ? JSON.parse(text) : text;
    if (typeof answer !== "string") expect(departs(id, reply.status(), answer), id).toEqual([]);
    return answer as T;
  };
}
