/** A mail service that keeps every letter instead of delivering it. */
import { createServer, type AddressInfo, type Socket } from "node:net";
import { setTimeout as sleep } from "node:timers/promises";

export interface Letter {
  from: string;
  to: string;
  subject: string;
  headers: Map<string, string>;
  /** What a program that shows pages shows. */
  html: string;
  /** What any other one shows. */
  text: string;
}

/** Where the button of a letter leads. */
export function link(letter: Letter, text: string): string {
  const found = [...letter.html.matchAll(/<a href="([^"]+)"[^>]*>([^<]+)<\/a>/g)].find(([, , name]) => plain(name) === text);
  if (!found) throw new Error(`«${text}» is not in «${letter.subject}»`);
  return plain(found[1]);
}

const plain = (html: string) => html.replaceAll("&amp;", "&").replaceAll("&quot;", '"').replaceAll("&lt;", "<").replaceAll("&gt;", ">");

function quoted(text: string): Buffer {
  const joined = text.replace(/=\r?\n/g, "");
  const bytes: number[] = [];
  for (let i = 0; i < joined.length; i++) {
    if (joined[i] === "=") {
      bytes.push(Number.parseInt(joined.slice(i + 1, i + 3), 16));
      i += 2;
    } else bytes.push(joined.charCodeAt(i));
  }
  return Buffer.from(bytes);
}

function decoded(body: string, encoding = "7bit"): string {
  if (encoding === "base64") return Buffer.from(body, "base64").toString("utf8");
  if (encoding === "quoted-printable") return quoted(body).toString("utf8");
  return Buffer.from(body, "latin1").toString("utf8");
}

/** The words of a header, which travel encoded when they have accents. */
const words = (text: string) =>
  text
    .replace(/\?=\s+=\?/g, "?==?")
    .replace(/=\?utf-8\?([bq])\?([^?]*)\?=/gi, (_, kind: string, part: string) =>
      kind.toLowerCase() === "b" ? Buffer.from(part, "base64").toString("latin1") : quoted(part.replaceAll("_", " ")).toString("latin1"),
    );

function split(raw: string): [Map<string, string>, string] {
  const cut = raw.indexOf("\r\n\r\n");
  const lines = raw.slice(0, cut).replace(/\r\n[ \t]+/g, " ").split("\r\n");
  const headers = new Map(lines.map((line) => [line.slice(0, line.indexOf(":")).toLowerCase(), line.slice(line.indexOf(":") + 1).trim()]));
  return [headers, raw.slice(cut + 4)];
}

function read(raw: string, from: string, to: string): Letter {
  const [headers, body] = split(raw);
  const boundary = /boundary="?([^";]+)/.exec(headers.get("content-type") ?? "")?.[1];
  const letter: Letter = { from, to, headers, html: "", text: "", subject: "" };
  letter.subject = Buffer.from(words(headers.get("subject") ?? ""), "latin1").toString("utf8");
  for (const part of body.split(`--${boundary}`).slice(1, -1)) {
    const [own, content] = split(part.replace(/^\r\n/, ""));
    const text = decoded(content, own.get("content-transfer-encoding")).trim();
    if (own.get("content-type")?.startsWith("text/html")) letter.html = text;
    else letter.text = text;
  }
  return letter;
}

export class Mail {
  readonly letters: Letter[] = [];
  /** What it answers instead of taking a letter, such as `451 4.7.1 Try later`. */
  refusal = "";
  /** The user and the password without which it takes nothing. */
  login?: [string, string];
  #server = createServer((socket) => this.#talk(socket));
  #open = new Set<Socket>();

  static async open(): Promise<Mail> {
    const mail = new Mail();
    await new Promise<void>((ready) => mail.#server.listen(0, "127.0.0.1", ready));
    return mail;
  }

  /** What an installation needs to send its letters here. */
  get settings(): Record<string, string> {
    const { port } = this.#server.address() as AddressInfo;
    return { TRAZA_SMTP: `smtp://127.0.0.1:${port}`, TRAZA_MAIL_FROM: "Traza <avisos@traza.example>" };
  }

  sent = (to: string, subject: string | RegExp = "") =>
    this.letters.filter((letter) => letter.to === to && (typeof subject === "string" ? letter.subject.includes(subject) : subject.test(letter.subject)));

  /** Waits for the last letter that somebody gets about something. */
  async read(to: string, subject: string | RegExp = "", count = 1): Promise<Letter> {
    const until = Date.now() + 40_000;
    while (Date.now() < until) {
      const found = this.sent(to, subject);
      if (found.length >= count) return found[found.length - 1];
      await sleep(100);
    }
    const others = this.letters.map((letter) => `${letter.to}: ${letter.subject}`).join("\n");
    throw new Error(`No letter for ${to} about ${subject}. These came:\n${others}`);
  }

  async close() {
    for (const socket of this.#open) socket.destroy();
    await new Promise((done) => this.#server.close(done));
  }

  #talk(socket: Socket) {
    this.#open.add(socket);
    socket.on("close", () => this.#open.delete(socket)).on("error", () => {});
    socket.setEncoding("latin1");
    const say = (line: string) => socket.write(`${line}\r\n`);
    let [pending, from, to] = ["", "", ""];
    let [writing, known] = [false, false];
    say("220 correo.example");
    socket.on("data", (part: string) => {
      pending += part;
      for (;;) {
        const end = pending.indexOf(writing ? "\r\n.\r\n" : "\r\n");
        if (end < 0) return;
        const line = pending.slice(0, end);
        pending = pending.slice(end + (writing ? 5 : 2));
        if (writing) {
          writing = false;
          this.letters.push(read(line.replace(/\r\n\.\./g, "\r\n."), from, to));
          say("250 Ok");
        } else if (/^(EHLO|HELO)/i.test(line)) {
          say("250-correo.example");
          say(this.login ? "250 AUTH PLAIN" : "250 8BITMIME");
        } else if (/^AUTH PLAIN/i.test(line)) {
          const [, user, password] = Buffer.from(line.slice(11), "base64").toString().split("\0");
          known = user === this.login?.[0] && password === this.login?.[1];
          say(known ? "235 Ok" : "535 5.7.8 Credentials not accepted");
        } else if (/^MAIL FROM/i.test(line)) {
          from = /<([^>]*)>/.exec(line)?.[1] ?? "";
          say(this.login && !known ? "530 5.7.0 Authentication required" : this.refusal || "250 Ok");
        } else if (/^RCPT TO/i.test(line)) {
          to = /<([^>]*)>/.exec(line)?.[1] ?? "";
          say("250 Ok");
        } else if (/^DATA/i.test(line)) {
          writing = true;
          say("354 Go on");
        } else if (/^QUIT/i.test(line)) {
          say("221 Bye");
          socket.end();
        } else say("250 Ok");
      }
    });
  }
}
