/** What a PDF shows on its pages, and everything else that somebody could read inside it. */
import { inflateSync } from "node:zlib";

/** One object of the file: what it declares and its content, already open. */
type Part = { head: string; body: string };
type Letters = Map<string, string>;

/** Spaces, breaks and hyphens that only depend on where a line ended. */
const squeeze = (text: string) => text.normalize("NFC").replace(/[\s\u00a0\u00ad\u200b]+/g, "").toLowerCase();

export class Pdf {
  readonly pages: string[];
  /** Titles, authors, labels, addresses and any content that no page shows. */
  readonly rest: string;

  constructor(file: Buffer) {
    const parts = read(file.toString("latin1"));
    const numbered = [...parts.values()];
    const shown = numbered.filter(({ head }) => /\/Type\s*\/Page\b(?!s)/.test(head));
    this.pages = shown.map(({ head }) => told(parts, head));
    const words = numbered.flatMap(({ head, body }) => [...strings(head).map(plain), Buffer.from(body, "latin1").toString("utf8")]);
    this.rest = words.join("\n");
  }

  get text(): string {
    return this.pages.join("\n");
  }

  /** Whether a reader finds this text on a page. */
  shows(text: string): boolean {
    return squeeze(this.text).includes(squeeze(text));
  }

  /** Whether this text is anywhere in the file, on a page or not. */
  holds(text: string): boolean {
    return this.shows(text) || squeeze(this.rest).includes(squeeze(text));
  }
}

/** Every object, found with the table at the end of the file. */
function read(file: string): Map<number, Part> {
  const start = Number(/startxref\s+(\d+)/.exec(file)?.[1]);
  const places = [...file.slice(start).matchAll(/^(\d{10}) \d{5} n/gm)].map(([, place]) => Number(place)).sort((a, b) => a - b);
  if (places.length === 0) throw new Error("this PDF has no table of objects");
  const parts = new Map<number, Part>();
  places.forEach((place, at) => {
    const text = file.slice(place, places[at + 1] ?? start);
    const number = Number(/^(\d+) 0 obj/.exec(text)?.[1]);
    const from = /stream\r?\n/.exec(text);
    if (!from || !text.includes("endstream")) return void parts.set(number, { head: text, body: "" });
    const head = text.slice(0, from.index);
    const size = Number(/\/Length\s+(\d+)/.exec(head)?.[1]);
    const inside = Buffer.from(text.slice(from.index + from[0].length).slice(0, size), "latin1");
    const body = head.includes("/FlateDecode") ? inflateSync(inside) : inside;
    parts.set(number, { head, body: body.toString("latin1") });
  });
  return parts;
}

/** What one page says, in the order it is drawn. */
function told(parts: Map<number, Part>, page: string): string {
  const [, contents] = /\/Contents\s+(\d+) 0 R/.exec(page)!;
  const [, resources] = /\/Resources\s+(\d+) 0 R/.exec(page)!;
  const fonts = new Map<string, Letters>();
  const named = /\/Font\s*<<([^>]*)>>/.exec(parts.get(Number(resources))!.head)?.[1] ?? "";
  for (const [, name, number] of named.matchAll(/\/(\w+)\s+(\d+) 0 R/g)) {
    const map = /\/ToUnicode\s+(\d+) 0 R/.exec(parts.get(Number(number))!.head)?.[1];
    fonts.set(name!, letters(parts.get(Number(map))?.body ?? ""));
  }
  let font: Letters = new Map();
  let said = "";
  for (const [, block] of parts.get(Number(contents))!.body.matchAll(/\bBT\b([\s\S]*?)\bET\b/g)) {
    for (const { name, text } of tokens(block!)) {
      if (name) font = fonts.get(name) ?? font;
      for (const [glyph] of (text ?? "").matchAll(/[\s\S]{2}/g)) said += font.get(glyph) ?? "\ufffd";
    }
    said += "\n";
  }
  return said;
}

/** The letters that each glyph of a font stands for. */
function letters(map: string): Letters {
  const found: Letters = new Map();
  const bytes = (hex: string) => Buffer.from(hex, "hex").toString("latin1");
  const wide = (hex: string) => Buffer.from(hex, "hex").swap16().toString("utf16le");
  for (const [, from, to] of map.matchAll(/^<([0-9A-F]{4})>\s+<([0-9A-F]+)>$/gim)) found.set(bytes(from!), wide(to!));
  return found;
}

type Token = { name?: string; text?: string };

/** The fonts and the strings of a piece of the file, in order. */
function* tokens(body: string): Generator<Token> {
  for (let at = 0; at < body.length; at += 1) {
    const rest = body.slice(at, at + 80);
    if (body[at] === "(") {
      const [text, end] = literal(body, at);
      yield { text };
      at = end;
    } else if (/^<[0-9A-F]+>?/i.test(rest)) {
      const end = body.indexOf(">", at);
      yield { text: Buffer.from(body.slice(at + 1, end), "hex").toString("latin1") };
      at = end;
    } else {
      const name = /^\/(\w+) [\d.]+ Tf\b/.exec(rest)?.[1];
      if (name) yield { name };
    }
  }
}

const SIGNS: Record<string, string> = { n: "\n", r: "\r", t: "\t", b: "\b", f: "\f" };

/** The string that opens at a parenthesis, and where it closes. Pairs inside it are not marked. */
function literal(body: string, start: number): [text: string, end: number] {
  let text = "";
  let deep = 0;
  for (let at = start; at < body.length; at += 1) {
    const sign = body[at]!;
    if (sign === "\\") {
      const octal = /^[0-7]{1,3}/.exec(body.slice(at + 1, at + 4))?.[0];
      text += octal ? String.fromCodePoint(Number.parseInt(octal, 8)) : (SIGNS[body[at + 1]!] ?? body[at + 1]);
      at += octal ? octal.length : 1;
      continue;
    }
    if (sign === "(" && (deep += 1) === 1) continue;
    if (sign === ")" && (deep -= 1) === 0) return [text, at];
    text += sign;
  }
  throw new Error("a string of this PDF never closes");
}

function strings(head: string): string[] {
  return [...tokens(head)].flatMap(({ text }) => text ?? []);
}

/** Text outside the pages is written in one of two ways. */
function plain(text: string): string {
  const bytes = Buffer.from(text, "latin1");
  return text.startsWith("\u00fe\u00ff") ? bytes.subarray(2).swap16().toString("utf16le") : text;
}
