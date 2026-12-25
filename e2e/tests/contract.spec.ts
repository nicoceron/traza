/** Every operation of the published contract is there, for whoever connects another program. */
import { expect, test, type APIResponse } from "@playwright/test";
import { departs, operations } from "../support/contract.js";
import { fresh } from "./integration.js";

test.describe.configure({ mode: "parallel", timeout: 180_000 });

type Operation = (typeof operations)[number];
type Failure = { error: { code: string; safe_message: string } };
/** What Traza answers when nobody attends an address. A record that does not exist says something else. */
const NOBODY = /^Esa (página no existe o cambió de dirección|acción no existe en esta dirección)\.$/;
const GROUPS = 6;

for (let group = 0; group < GROUPS; group += 1) {
  test(`every operation of the contract answers what it says, part ${group + 1}`, async ({ request }) => {
    const missing: string[] = [];
    const wrong: string[] = [];
    const ask = (operation: Operation): Promise<APIResponse> =>
      request.fetch(operation.path.replace(/\{[^}]+\}/g, "no-existe"), {
        method: operation.method,
        headers: operation.method === "GET" ? {} : { "Idempotency-Key": fresh() },
        ...(operation.method === "GET" ? {} : { data: {} }),
      });
    for (const operation of operations.filter((_, at) => at % GROUPS === group)) {
      const name = `${operation.operationId} (${operation.method} ${operation.path})`;
      const reply = await ask(operation);
      const status = reply.status();
      const json = reply.headers()["content-type"]?.includes("json");
      const answer: unknown = json ? await reply.json() : null;
      if (status === 404 && NOBODY.test((answer as Failure).error.safe_message)) missing.push(name);
      else if (status === 500) wrong.push(`${name} broke`);
      else if (json) wrong.push(...departs(operation.operationId, status, answer));
    }
    expect(missing).toEqual([]);
    expect(wrong).toEqual([]);
  });
}
