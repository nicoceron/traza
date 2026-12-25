/**
 * The national open data portal, played by this computer. It keeps its own tables and answers the
 * questions of Traza in the language of the real one, so nothing of the government is ever asked.
 *
 * By hand, `node e2e/support/portal.ts` opens it with the made-up tables and says how to use it.
 */
import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import { DatabaseSync, type SQLInputValue } from "node:sqlite";
import { setTimeout as sleep } from "node:timers/promises";
import { zstdDecompressSync } from "node:zlib";
import { now } from "./clock.ts";
import { NOWHERE } from "./program.ts";
import { json, listen } from "./server.ts";

export const HOST = "www.datos.gov.co";
/** The tables of each group that a complete copy may bring. */
export const COPIES = {
  pagos: ["uymx-8p3j"],
  contratos: ["jbjy-vk9h", "qmzu-gj57", "u8cx-r425", "u99c-7mfm", "gjp9-cutm", "mfmm-jqmq"],
  compras: ["p6dx-8zbt", "wi7w-2nvm", "b28v-edj8", "9sue-ezhx", "rgxm-mmea", "3hdv-smhz"],
  gasto: ["it5q-hg94", "4n4q-k399", "4f7r-epif", "uwns-mbwd", "5c7g-ptic"],
};
const CRATES = join(import.meta.dirname, "../../crates");

/** The same shape as the sample tables that each part of Traza brings. */
export interface Table {
  dataset: string;
  name: string;
  columns: [name: string, type: string][];
  rows: Record<string, unknown>[];
  licence?: string;
}

interface Kept extends Table {
  updated: number;
}

const KEYWORDS = new Set([
  "and", "or", "not", "like", "between", "in", "is", "null", "as", "asc", "desc", "distinct",
  "count", "sum", "min", "max", "avg", "upper", "lower", "starts_with", "date_trunc_ym", "date_trunc_y", "date_extract_y",
]);
const TOKENS = /'(?:[^']|'')*'|:?[A-Za-z_][\w:]*|\d+(?:\.\d+)?|<=|>=|!=|<>|[-+*/()<>=,]|\s+/gy;

/** SoQL is close to SQL. A word that is neither of the language nor of the table is an error, as in the portal. */
function translate(text: string, known: Set<string>): string {
  let sql = "";
  TOKENS.lastIndex = 0;
  while (TOKENS.lastIndex < text.length) {
    const at = TOKENS.lastIndex;
    const token = TOKENS.exec(text)?.[0];
    if (token === undefined) throw new Error(`malformed-query: ${text.slice(at, at + 40)}`);
    const word = token.toLowerCase();
    if (!/^:?[A-Za-z_]/.test(token)) sql += token;
    else if (word === "true" || word === "false") sql += word === "true" ? "1" : "0";
    else if (known.has(token)) sql += `"${token}"`;
    else if (KEYWORDS.has(word)) sql += word;
    else throw new Error(`no-such-column: ${token}`);
  }
  return sql;
}

const names = (table: Table) => new Set([":id", ":updated_at", ...table.columns.map(([name]) => name)]);
const aliases = (select: string) => [...select.matchAll(/\bas\s+([a-z_]\w*)/gi)].map((found) => found[1] as string);

function stored(value: unknown): SQLInputValue {
  if (value === undefined || value === null) return null;
  return typeof value === "boolean" ? Number(value) : typeof value === "object" ? JSON.stringify(value) : String(value);
}

export class Portal {
  /** Every address it was asked, in order. */
  readonly asked: URL[] = [];
  readonly #db = new DatabaseSync(":memory:");
  readonly #tables = new Map<string, Kept>();
  #next = 0;
  #refusal: { status: number; times: number } | undefined;
  #delay = 0;
  readonly #failing = new Set<string>();
  #server: Awaited<ReturnType<typeof listen>> | undefined;

  constructor() {
    this.#db.exec("PRAGMA case_sensitive_like = ON");
    const text = (name: string, work: (value: string) => string) =>
      this.#db.function(name, { deterministic: true }, (value) => (value === null ? null : work(String(value))));
    text("upper", (value) => value.toUpperCase());
    text("lower", (value) => value.toLowerCase());
    text("date_trunc_ym", (value) => `${value.slice(0, 7)}-01T00:00:00.000`);
    text("date_trunc_y", (value) => `${value.slice(0, 4)}-01-01T00:00:00.000`);
    text("date_extract_y", (value) => value.slice(0, 4));
    this.#db.function("starts_with", { deterministic: true }, (value, start) =>
      value === null ? null : Number(String(value).startsWith(String(start))),
    );
  }

  /** The made-up tables of every part of Traza. */
  static async samples(): Promise<Table[]> {
    const files = (await readdir(CRATES, { recursive: true })).filter((path) => /[/\\]sample[/\\][^/\\]+\.json$/.test(path));
    const tables = await Promise.all(files.map(async (path) => JSON.parse(await readFile(join(CRATES, path), "utf8"))));
    return tables.filter((table) => /^[a-z0-9]{4}-[a-z0-9]{4}$/.test(table.dataset));
  }

  /** Tables with the columns that the real portal described when the Atlas was made, without any of their rows. */
  static async described(datasets: string[]): Promise<Table[]> {
    const packed = await readFile(join(CRATES, "atlas/data/tables.jsonl.zst"));
    const wanted = new Set(datasets);
    const lines = zstdDecompressSync(packed).toString().split("\n");
    const tables = lines.filter((line) => wanted.has(line.slice(7, 16))).map((line) => JSON.parse(line));
    return tables.map(({ id, name, cols }) => ({ dataset: id, name, columns: cols.map((col: string[]) => [col[0], col[2]]), rows: [] }));
  }

  /** The made-up rows in tables as wide as the real ones, because a complete copy asks for more columns. */
  static async whole(datasets: string[]): Promise<Table[]> {
    const samples = new Map((await Portal.samples()).map(({ dataset, rows }) => [dataset, rows]));
    return (await Portal.described(datasets)).map((table) => ({ ...table, rows: samples.get(table.dataset) ?? [] }));
  }

  async open() {
    this.#server = await listen(async ({ url }, response) => {
      this.asked.push(url);
      await sleep(this.#delay);
      if (this.#refusal && this.#refusal.times-- > 0) return json(response, this.#refusal.status, { error: true });
      const [, view] = /^\/api\/views\/(.{9})\.json$/.exec(url.pathname) ?? [];
      const [, rows] = /^\/resource\/(.{9})\.json$/.exec(url.pathname) ?? [];
      const table = this.#tables.get(view ?? rows ?? "");
      if (table && this.#failing.has(table.dataset)) return json(response, 503, { error: true });
      if (!table) return json(response, 404, { code: "dataset.missing", error: true });
      if (view) return json(response, 200, this.#describe(table));
      try {
        json(response, 200, this.#answer(table, url.searchParams));
      } catch (error) {
        json(response, 400, { code: "query.soql", error: true, message: String(error) });
      }
    });
    return this;
  }

  async close() {
    await this.#server?.close();
    this.#db.close();
  }

  /** What tells Traza to come here instead of the real portal, and to reach nothing else. */
  get reroute() {
    return `${HOST}=${this.#server?.origin},${NOWHERE}`;
  }

  /** Every answer takes this long, in milliseconds. */
  slow(delay: number) {
    this.#delay = delay;
  }

  /** The next requests fail with this answer. */
  refuse(times: number, status = 503) {
    this.#refusal = { status, times };
  }

  /** One table stops answering while the rest of the portal goes on, until it `recovers`. */
  fail(dataset: string) {
    this.#failing.add(dataset);
  }

  recover(dataset: string) {
    this.#failing.delete(dataset);
  }

  /** Rows as they are now, to publish others that look like them. */
  rows(dataset: string, where: string): Record<string, unknown>[] {
    const columns = this.#table(dataset).columns.map(([name]) => `"${name}"`).join(", ");
    return this.#db.prepare(`SELECT ${columns} FROM "${dataset}" WHERE ${where}`).all();
  }

  /** Publishes a table, or replaces it as a publisher that uploads everything again. */
  publish(given: Table) {
    // The portal adds its own columns to every table, and some samples name them.
    const table = { ...given, columns: given.columns.filter(([name]) => !name.startsWith(":")) };
    const columns = table.columns.map(([name, type]) => `"${name}" ${type === "Number" ? "NUMERIC" : "TEXT"}`);
    this.#db.exec(`DROP TABLE IF EXISTS "${table.dataset}"`);
    this.#db.exec(`CREATE TABLE "${table.dataset}" (":id" TEXT PRIMARY KEY, ":updated_at" TEXT, ${columns.join(", ")})`);
    this.#tables.set(table.dataset, { ...table, updated: now().getTime() });
    this.add(table.dataset, table.rows);
  }

  add(dataset: string, rows: Record<string, unknown>[]) {
    const table = this.#table(dataset);
    const all = [":id", ":updated_at", ...table.columns.map(([name]) => name)];
    const insert = this.#db.prepare(
      `INSERT INTO "${dataset}" (${all.map((name) => `"${name}"`).join(", ")}) VALUES (${all.map(() => "?").join(", ")})`,
    );
    const now = this.#stamp(table);
    this.#db.exec("BEGIN");
    for (const row of rows) {
      const id = `row-${(++this.#next * 7919 % 1_000_003).toString(36).padStart(4, "0")}.${this.#next.toString(36)}`;
      insert.run(stored(row[":id"] ?? id), stored(row[":updated_at"] ?? now), ...table.columns.map(([name]) => stored(row[name])));
    }
    this.#db.exec("COMMIT");
  }

  /** Changes rows and stamps them, as an edit in the portal does. */
  change(dataset: string, set: Record<string, unknown>, where: string) {
    const now = this.#stamp(this.#table(dataset));
    const fields = Object.keys(set).map((name) => `"${name}" = ?`);
    return this.#db
      .prepare(`UPDATE "${dataset}" SET ${fields.join(", ")}, ":updated_at" = ? WHERE ${where}`)
      .run(...Object.values(set).map(stored), now).changes;
  }

  /** Deletions leave no stamp anywhere. */
  delete(dataset: string, where: string) {
    this.#stamp(this.#table(dataset));
    return this.#db.prepare(`DELETE FROM "${dataset}" WHERE ${where}`).run().changes;
  }

  /** Renames a column, which publishers do without telling anyone. */
  rename(dataset: string, from: string, to: string) {
    const table = this.#table(dataset);
    this.#db.exec(`ALTER TABLE "${dataset}" RENAME COLUMN "${from}" TO "${to}"`);
    table.columns = table.columns.map(([name, type]) => [name === from ? to : name, type]);
    this.#stamp(table);
  }

  #table(dataset: string): Kept {
    const table = this.#tables.get(dataset);
    if (!table) throw new Error(`${dataset} is not published here`);
    return table;
  }

  #stamp(table: Kept) {
    table.updated = Math.max(now().getTime(), table.updated + 1000);
    return new Date(table.updated).toISOString();
  }

  #describe(table: Kept) {
    return {
      id: table.dataset,
      name: table.name,
      licenseId: table.licence ?? "CC_40_BY_SA",
      rowsUpdatedAt: Math.floor(table.updated / 1000),
      columns: table.columns.map(([name, type]) => ({ fieldName: name, name, dataTypeName: type.toLowerCase().replace(" ", "_") })),
    };
  }

  #answer(table: Kept, asked: URLSearchParams) {
    const known = names(table);
    const select = asked.get("$select") ?? table.columns.map(([name]) => name).join(",");
    const words = new Set([...known, ...aliases(select)]);
    const part = (keyword: string, value: string | null) => (value ? ` ${keyword} ${translate(value, words)}` : "");
    const limit = Number(asked.get("$limit") ?? 1000);
    if (limit > 50_000) throw new Error("limit");
    const sql =
      `SELECT ${translate(select, words)} FROM "${table.dataset}"` +
      part("WHERE", asked.get("$where")) +
      part("GROUP BY", asked.get("$group")) +
      part("HAVING", asked.get("$having")) +
      part("ORDER BY", asked.get("$order")) +
      ` LIMIT ${limit} OFFSET ${Number(asked.get("$offset") ?? 0)}`;
    const types = new Map(table.columns);
    // Numbers travel as text, a box as true or false, and what is empty does not travel.
    const told = (name: string, value: unknown) => {
      const type = types.get(name)?.toLowerCase();
      if (type === "checkbox") return Boolean(Number(value));
      if (type === "url" && !String(value).startsWith("{")) return { url: value };
      return typeof value === "string" && value.startsWith("{") ? JSON.parse(value) : String(value);
    };
    return this.#db
      .prepare(sql)
      .all()
      .map((row) =>
        Object.fromEntries(
          Object.entries(row).filter(([, value]) => value !== null).map(([name, value]) => [name, told(name, value)]),
        ),
      );
  }
}

if (import.meta.main) {
  const portal = await new Portal().open();
  for (const table of await Portal.samples()) portal.publish(table);
  console.log(`TRAZA_REROUTE=${portal.reroute}`);
}
