/**
 * Traza as an operator runs it for other people: its own process, its own data folder and its
 * own address. The server the other specs use has no sign-in, so this is where entering is tried.
 */
import { once } from "node:events";
import { readdir, readFile } from "node:fs/promises";
import { createServer, type AddressInfo } from "node:net";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { setTimeout as sleep } from "node:timers/promises";
import { now } from "../support/clock.js";
import { folder, open, run } from "../support/program.js";

async function freePort(): Promise<number> {
  const probe = createServer().listen(0, "127.0.0.1");
  await once(probe, "listening");
  const { port } = probe.address() as AddressInfo;
  probe.close();
  return port;
}

export type Installation = Awaited<ReturnType<typeof installation>>;

export async function installation(settings: Record<string, string> = {}) {
  const { path, remove } = await folder();
  const port = await freePort();
  const origin = `http://localhost:${port}`;
  const own = { TRAZA_PORT: String(port), TRAZA_ORIGIN: origin, ...settings };
  const traza = await open(path, [], own);
  const files = async () =>
    Promise.all((await readdir(path)).map((name) => readFile(join(path, name)).catch(() => Buffer.alloc(0))));
  return {
    origin,
    /** A one-time link, printed on the computer where Traza runs. */
    link: async (person = "") => (await run(path, ["enlace", person], own)).out,
    /** Lets the term of everything in a table run out, as if days had passed. */
    expire(table: string) {
      const db = new DatabaseSync(join(path, "app.sqlite"), { timeout: 10_000 });
      db.prepare(`UPDATE ${table} SET expires_at = ?`).run(new Date(now().getTime() - 60_000).toISOString());
      db.close();
    },
    /** Makes days go by for the plans of everyone. */
    pass(days: number) {
      const db = new DatabaseSync(join(path, "app.sqlite"), { timeout: 10_000 });
      db.function("earlier", (text) => {
        const date = typeof text === "string" ? Date.parse(text) - days * 86_400_000 : undefined;
        return date === undefined ? null : new Date(date).toISOString().replace("Z", "000Z");
      });
      db.exec("UPDATE billing_term SET starts_at = earlier(starts_at), ends_at = earlier(ends_at), late_at = earlier(late_at)");
      db.close();
    },
    /** Name with which the payment service knows a workspace. */
    customer(workspace: string) {
      const db = new DatabaseSync(join(path, "app.sqlite"), { timeout: 10_000, readOnly: true });
      const found = db.prepare(
        "SELECT b.external_id FROM billing_workspace b JOIN identity_workspace w ON w.tenant_id = b.tenant_id WHERE w.display_name = ?",
      ).get(workspace) as { external_id: string };
      db.close();
      return found.external_id;
    },
    /** Chooses where the data comes from, on the computer where Traza runs, and waits until it does. */
    async supply(mode: string) {
      const { code, err } = await run(path, ["datos", mode], own);
      if (code) throw new Error(err);
      while (!traza.log().includes(`"supply":"${mode}"`)) await sleep(100);
    },
    /** Everything it has written, in its log and in its folder. */
    written: async () => [Buffer.from(traza.log()), ...(await files())],
    log: traza.log,
    async stop() {
      await traza.stop();
      await remove();
    },
  };
}
