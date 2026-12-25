/** What the specs about leaving share: a workspace with one of everything, and its copy once opened. */
import { expect, type Page } from "@playwright/test";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, join, normalize } from "node:path";
import { openCounterparty } from "./cases.js";
import { pdf, photo } from "./records.files.js";
import { upload } from "./records.steps.js";
import { bring, createList, decide, issue, press } from "./reports.js";
import { CLEANING, investigate } from "./research.js";

/** Leaves one of everything in a workspace. Whatever a person writes in it has `mark`. */
export async function fill(page: Page, mark: string) {
  const title = `Compra de papel ${mark}`;
  const work = await openCounterparty(page, title);
  await upload(page, work, pdf(`Certificado ${mark}.pdf`, [`Certificado que solo tiene ${mark}`]));
  await upload(page, work, photo(`Bodega ${mark}.png`));
  await decide(page, work, "Falta información", `Falta el registro de ${mark}`);
  await issue(page, work);
  await expect(page.getByRole("link", { name: "Descargar PDF" })).toBeVisible({ timeout: 40_000 });
  const list = await createList(page, `Excluidos ${mark}`);
  await bring(page, list, [["Nombre", "NIT", "Categoría"], [`Empresa de ${mark}`, "999000104", "Conflicto"]]);
  await investigate(page, CLEANING);
  await page.goto("/customers/709000201");
  await press(page, "Seguir");
  await expect(page.getByText("Ya lo sigues.")).toBeVisible();
  return { title, work };
}

/** What a page of the copy has that only works in Traza, and its links that lead nowhere. */
export function faults(copy: Map<string, Buffer>): string[] {
  const pages = [...copy].filter(([name]) => name.endsWith(".html")).map(([name, body]) => [name, body.toString()] as const);
  const ids = new Map(pages.map(([name, text]) => [name, new Set([...text.matchAll(/\sid="?([^"\s>]+)/g)].map(([, id]) => id))]));
  return pages.flatMap(([name, text]) => {
    const tags = [...text.matchAll(/<(?:form|script|button|dialog|input|select|textarea|iframe)\b[^>]*>/g)].map(([tag]) => tag);
    const addresses = [...text.matchAll(/\s(?:href|src)="([^"]*)"/g)].map(([, address]) => address.replaceAll("&amp;", "&"));
    const lost = addresses.filter((address) => {
      if (/^(https:|mailto:)/.test(address)) return false;
      const [path, id] = address.split("#");
      const to = path ? normalize(join(dirname(name), decodeURIComponent(path))) : name;
      return !copy.has(to) || (id && ids.has(to) && !ids.get(to)!.has(decodeURIComponent(id)));
    });
    return [...tags, ...lost].map((one) => `${name}: ${one}`);
  });
}

/** Opens the compressed file in a folder. */
export async function open(copy: Map<string, Buffer>, folder: string) {
  for (const [name, body] of copy) {
    await mkdir(dirname(join(folder, name)), { recursive: true });
    await writeFile(join(folder, name), body);
  }
}

/** The files that say any of some words. */
export const saying = (files: Iterable<[string, Buffer]>, words: Iterable<string>) => {
  const wanted = [...words];
  return [...files].flatMap(([name, body]) => wanted.filter((word) => body.includes(word)).map((word) => `${name}: ${word}`));
};
