/**
 * Traza as an operator runs it for other people: its own process, its own data folder and its
 * own address. The server the other specs use has no sign-in, so this is where entering is tried.
 */
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readdir, readFile, rm } from "node:fs/promises";
import { createServer, type AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { setTimeout as sleep } from "node:timers/promises";
import { promisify } from "node:util";

const ROOT = join(import.meta.dirname, "../..");
const HOSTED = ["run", "--quiet", "-p", "traza-access", "--example", "hosted"];
/** The first run compiles the server. */
const START = 280_000;

async function freePort(): Promise<number> {
  const probe = createServer().listen(0, "127.0.0.1");
  await once(probe, "listening");
  const { port } = probe.address() as AddressInfo;
  probe.close();
  return port;
}

export type Installation = Awaited<ReturnType<typeof installation>>;

export async function installation(settings: Record<string, string> = {}) {
  const data = await mkdtemp(join(tmpdir(), "traza-entrada-"));
  const port = await freePort();
  const origin = `http://localhost:${port}`;
  const options = {
    cwd: ROOT,
    env: { ...process.env, TRAZA_PORT: String(port), TRAZA_DATA: data, ...settings },
  };
  let log = "";
  const server = spawn("cargo", HOSTED, options);
  for (const part of [server.stdout, server.stderr]) part.on("data", (text) => (log += text));
  const alive = () => fetch(`${origin}/health/live`).then((reply) => reply.ok, () => false);
  const until = Date.now() + START;
  while (!(await alive())) {
    if (server.exitCode !== null || Date.now() > until) throw new Error(`Traza did not start\n${log}`);
    await sleep(250);
  }
  const files = async () =>
    Promise.all((await readdir(data)).map((name) => readFile(join(data, name)).catch(() => Buffer.alloc(0))));
  return {
    origin,
    /** A one-time link, printed on the computer where Traza runs. */
    async link(person = "") {
      const { stdout } = await promisify(execFile)("cargo", [...HOSTED, "--", "enlace", person], options);
      return stdout.trim();
    },
    /** Lets the term of everything in a table run out, as if days had passed. */
    expire(table: string) {
      const db = new DatabaseSync(join(data, "app.sqlite"), { timeout: 10_000 });
      db.prepare(`UPDATE ${table} SET expires_at = ?`).run(new Date(Date.now() - 60_000).toISOString());
      db.close();
    },
    /** Everything it has written, in its log and in its folder. */
    written: async () => [Buffer.from(log), ...(await files())],
    log: () => log,
    async stop() {
      server.kill();
      if (server.exitCode === null && server.signalCode === null) await once(server, "exit");
      await rm(data, { recursive: true, force: true });
    },
  };
}
