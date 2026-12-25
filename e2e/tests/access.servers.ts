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
import { go, now } from "../support/clock.js";
import { folder, open, run } from "../support/program.js";
import { unzip } from "../support/zip.js";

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
  let traza = await open(path, [], own);
  let earlier = "";
  const log = () => earlier + traza.log();
  const files = async () =>
    Promise.all((await readdir(path)).map((name) => readFile(join(path, name)).catch(() => Buffer.alloc(0))));
  const stored = <T>(work: (db: DatabaseSync) => T): T => {
    const db = new DatabaseSync(join(path, "app.sqlite"), { timeout: 10_000 });
    try {
      return work(db);
    } finally {
      db.close();
    }
  };
  return {
    origin,
    /** A one-time link, printed on the computer where Traza runs. */
    link: async (person = "") => (await run(path, ["enlace", person], own)).out,
    /** Lets the term of everything in a table run out, as if days had passed. */
    expire: (table: string) =>
      stored((db) => db.prepare(`UPDATE ${table} SET expires_at = ?`).run(new Date(now().getTime() - 60_000).toISOString())),
    /** Makes days go by for the plans of everyone. */
    pass: (days: number) =>
      stored((db) => {
        db.function("earlier", (text) => {
          const date = typeof text === "string" ? Date.parse(text) - days * 86_400_000 : undefined;
          return date === undefined ? null : new Date(date).toISOString().replace("Z", "000Z");
        });
        db.exec("UPDATE billing_term SET starts_at = earlier(starts_at), ends_at = earlier(ends_at), late_at = earlier(late_at)");
      }),
    /** The last day of every workspace that is going to be erased came a minute ago. */
    due: () => stored((db) => db.prepare("UPDATE leaving SET due_at = ?").run(new Date(now().getTime() - 60_000).toISOString().replace("Z", "000Z"))),
    /** Closes it and opens it again some days after the one of the data, for everyone who uses it. */
    async day(days: number) {
      await traza.stop();
      earlier = log();
      go(days);
      traza = await open(path, [], own);
    },
    /** Whoever chose what to receive by email gets it at any hour, so that a test can run at night. */
    early: () => stored((db) => db.exec("UPDATE mail_reader SET hour = 0")),
    /** Name with which the payment service knows a workspace. */
    customer: (workspace: string) =>
      stored((db) => {
        const found = db.prepare(
          "SELECT b.external_id FROM billing_workspace b JOIN identity_workspace w ON w.tenant_id = b.tenant_id WHERE w.display_name = ?",
        );
        return (found.get(workspace) as { external_id: string }).external_id;
      }),
    /** Chooses where the data comes from, on the computer where Traza runs, and waits until it does. */
    async supply(mode: string, ...tables: string[]) {
      const { code, err } = await run(path, ["datos", mode, ...tables], own);
      if (code) throw new Error(err);
      while (!log().includes(`"supply":"${mode}"`)) await sleep(100);
    },
    /** A command of its operator, on the computer where Traza runs. */
    command: (...args: string[]) => run(path, args, own),
    /** Closes it, goes back to a copy as its operator does, and opens it again. */
    async restore(copy: string) {
      await traza.stop();
      earlier = log();
      const told = await run(path, ["recuperar", copy], own);
      traza = await open(path, [], own);
      return told;
    },
    /** Every file of its folder by its place, and what the copies in it have inside. */
    async everything() {
      const found = new Map<string, Buffer>();
      for (const place of await readdir(path, { recursive: true })) {
        const bytes = await readFile(join(path, place)).catch(() => undefined);
        if (!bytes) continue;
        found.set(place, bytes);
        if (place.endsWith(".zip")) for (const [name, part] of unzip(bytes)) found.set(join(place, name), part);
      }
      return found;
    },
    /** Everything it has written, in its log and in its folder. */
    written: async () => [Buffer.from(log()), ...(await files())],
    log,
    async stop() {
      await traza.stop();
      go(0);
      await remove();
    },
  };
}
