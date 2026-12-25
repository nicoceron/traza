/** The files that the lists of the market give, read as a spreadsheet in Spanish reads them. */
import { expect, type Page } from "@playwright/test";
import { day } from "../support/clock.js";
import { sheet } from "../support/xlsx.js";
import { download } from "./reports.js";

/** One row of a file, by the name of each column. */
export type Row = Record<string, string>;
export type File = { name: string; columns: string[]; rows: Row[] };

/** The cells of a file with semicolons. The ones in quotes may have anything inside. */
function cells(text: string): string[][] {
  const rows: string[][] = [[]];
  for (const [, quoted, plain, end] of text.matchAll(/(?:"((?:[^"]|"")*)"|([^;"\r\n]*))(;|\r?\n|$)/g)) {
    if (end === "" && plain === "" && rows.at(-1)!.length === 0) break;
    rows.at(-1)!.push(quoted?.replaceAll('""', '"') ?? plain!);
    if (end !== ";" && end !== "") rows.push([]);
    if (end === "") break;
  }
  return rows.filter((row) => row.length > 0);
}

/** Decimals have a comma where people read them and a point inside a workbook. */
const pointed = (cell: string) => (/^-?\d+,\d+$/.test(cell) ? cell.replace(",", ".") : cell);

function table(name: string, all: string[][]): File {
  const [columns, ...rows] = all as [string[], ...string[][]];
  return { name, columns, rows: rows.map((row) => Object.fromEntries(columns.map((column, at) => [column, row[at] ?? ""]))) };
}

/** Takes the list in view away, in the format that spreadsheets in Spanish open with two clicks. */
export async function taken(page: Page): Promise<File> {
  const { name, bytes } = await download(page, page.getByRole("link", { name: "Descargar en CSV" }));
  const text = bytes.toString("utf8");
  expect(text.startsWith("\ufeff"), "Excel needs this mark to read the accents").toBe(true);
  return table(name, cells(text.slice(1)).map((row) => row.map(pointed)));
}

/** Takes the list in both formats, which say the same, and returns it. */
export async function both(page: Page): Promise<File> {
  const file = await taken(page);
  const { name, bytes } = await download(page, page.getByRole("link", { name: "Descargar en Excel" }));
  expect(name).toBe(file.name.replace(/csv$/, "xlsx"));
  const book = table(name, sheet(bytes));
  expect(book.columns).toEqual(file.columns);
  expect(book.rows).toEqual(file.rows);
  expect(file.name).toMatch(new RegExp(`^traza-[a-z0-9_-]+-${day()}\\.csv$`));
  // Nobody can take the made-up rows for real ones, not even after copying only a few.
  for (const row of file.rows) expect(row.Fuente).toMatch(/^SECOP II, .*datos de ejemplo inventados|^Registro.*datos de ejemplo inventados/);
  return file;
}

export const sum = (rows: Row[], column: string) => rows.reduce((total, row) => total + Number(row[column] || 0), 0);
