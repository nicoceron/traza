/** The program itself, started from a terminal as a person does. `TRAZA_BIN` names one already built. */
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as sleep } from "node:timers/promises";
// The program opens on the same day as the tests.
import "./clock.ts";

const ROOT = join(import.meta.dirname, "../..");
const BUILT = process.env.TRAZA_BIN;
const [PROGRAM, FIRST]: [string, string[]] = BUILT ? [BUILT, []] : ["cargo", ["run", "--quiet", "-p", "traza", "--"]];
/** The first run may have to compile everything. */
const START = 580_000;

type Settings = Record<string, string>;
/** Where nobody answers. No test ever reaches a real source. */
export const NOWHERE = "*=http://127.0.0.1:9";
const surroundings = (folder: string, settings: Settings) => ({
  cwd: ROOT,
  env: { ...process.env, TRAZA_DATA: folder, TRAZA_REROUTE: NOWHERE, ...settings },
});

/** A folder of its own, that goes away with the test. */
export async function folder() {
  const path = await mkdtemp(join(tmpdir(), "traza-e2e-"));
  return { path, remove: () => rm(path, { recursive: true, force: true }) };
}

/** Runs a command that ends by itself and returns what it wrote. */
export function run(folder: string, args: string[], settings: Settings = {}) {
  return new Promise<{ code: number; out: string; err: string }>((resolve) => {
    execFile(PROGRAM, [...FIRST, ...args], surroundings(folder, settings), (error, out, err) =>
      resolve({ code: error ? Number(error.code ?? 1) : 0, out: out.trim(), err: err.trim() }),
    );
  });
}

export type Program = Awaited<ReturnType<typeof open>>;

/** Opens Traza without a browser and waits until it answers at `origin`, or where it says. */
export async function open(folder: string, args: string[] = [], settings: Settings = {}) {
  const server = spawn(PROGRAM, [...FIRST, ...args, "--sin-navegador"], surroundings(folder, settings));
  let log = "";
  for (const part of [server.stdout, server.stderr]) part.on("data", (text) => (log += text));
  const ended = once(server, "exit").then(([code]) => code as number | null);
  const said = () => settings.TRAZA_ORIGIN ?? /abierta en (\S+)/.exec(log)?.[1];
  const alive = async () => {
    const origin = said();
    return !!origin && fetch(`${origin}/health/live`).then((reply) => reply.ok, () => false);
  };
  const until = Date.now() + START;
  while (!(await alive())) {
    if (server.exitCode !== null || Date.now() > until) throw new Error(`Traza did not start\n${log}`);
    await sleep(100);
  }
  return {
    origin: said() as string,
    log: () => log,
    /** How the program ended, once it does. */
    ended,
    /** What Control + C does. */
    async stop() {
      server.kill("SIGINT");
      return ended;
    },
  };
}
