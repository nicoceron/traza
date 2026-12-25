/** A Claude that says what a test tells it to, so that nobody pays for an answer nor sends anything out. */
import type { ServerResponse } from "node:http";
import { json, listen, type Asked, type Json } from "./server.js";

type Block = Json & { type: string };
interface Request {
  model: string;
  system: { text: string }[];
  tools: { name: string; description: string; strict?: boolean; input_schema: Json }[];
  messages: { role: string; content: string | Block[] }[];
  output_config: { effort: string; format: Json };
  fallbacks: unknown;
}
export interface Sentence {
  texto: string;
  clase: "hecho" | "cifra" | "inferencia" | "limite";
  registros: string[];
}
type Usage = { input_tokens?: number; output_tokens?: number; cache_read_input_tokens?: number; cache_creation_input_tokens?: number };
type Said = { content: Block[]; stop_reason: string; model?: string; usage?: Usage } | { status: number; kind: string };
/** What it does in one turn, after reading everything said until then. */
export type Turn = (talk: Talk) => Said | Promise<Said>;

/** One request, as Claude receives it. */
export class Talk {
  readonly request: Request;
  constructor(body: string) {
    this.request = JSON.parse(body) as Request;
  }
  /** The first message, with what the person asked. */
  get question(): string {
    return written(this.request.messages[0]?.content ?? "");
  }
  /** What the last message says: the results of the last calls, or what Traza answered. */
  get last(): string {
    return written(this.request.messages.at(-1)?.content ?? "");
  }
  /** Everything that was read until now. */
  get read(): string {
    return this.request.messages.filter(({ role }) => role === "user").map(({ content }) => written(content)).join("\n");
  }
  /** The names of the records whose text has every one of these words. */
  records(...words: string[]): string[] {
    const pieces = this.read.split(/^(?=\[r\d+\] )/m).filter((piece) => piece.startsWith("[r"));
    const found = pieces.filter((piece) => words.every((word) => piece.includes(word)));
    return [...new Set(found.map((piece) => /^\[(r\d+)\]/.exec(piece)![1]!))];
  }
  record(...words: string[]): string {
    const [first] = this.records(...words);
    if (!first) throw new Error(`no record says ${words.join(", ")} in\n${this.read}`);
    return first;
  }
}

function written(content: string | Block[]): string {
  if (typeof content === "string") return content;
  return content.map((block) => {
    if (block.type === "tool_result") return written(block.content as string | Block[]);
    return typeof block.text === "string" ? block.text : "";
  }).join("\n");
}

let calls = 0;
/** Asks some readers at the same time. */
export const reads = (...asked: [name: string, input: Json][]): Said => ({
  stop_reason: "tool_use",
  content: asked.map(([name, input]) => ({ type: "tool_use", id: `toolu_${++calls}`, name, input })),
});
export const writes = (value: unknown, more: { model?: string; usage?: Usage } = {}): Said => ({
  stop_reason: "end_turn",
  content: [{ type: "text", text: JSON.stringify(value), citations: null }],
  ...more,
});
/** An answer in one part, or with the parts that it says. */
export const answers = (sentences: Sentence[], more: Json = {}): Said =>
  writes({ partes: [{ titulo: null, frases: sentences }], advertencias: [], sin_responder: [], fuera_de_traza: false, ...more });
export const refuses = (): Said => ({ stop_reason: "refusal", content: [] });
export const fails = (status: number, kind: string): Said => ({ status, kind });

export class Claude {
  /** Every request, with its headers. */
  readonly asked: (Asked & { talk?: Talk })[] = [];
  /** What a test did not find in what it was told. */
  readonly problems: unknown[] = [];
  /** The only key that works. */
  key = "sk-ant-api03-una-clave-inventada-para-probar";
  #turns: Turn[] = [];
  #server?: Awaited<ReturnType<typeof listen>>;

  async open() {
    this.#server = await listen((asked, response) => this.#answer(asked, response));
    return this;
  }
  close = () => this.#server?.close();
  /** Sends what is for Anthropic here, and everything else nowhere. */
  get reroute() {
    return `api.anthropic.com=${this.#server?.origin},*=http://127.0.0.1:9`;
  }
  /** What it will do from now on, one turn after another. */
  will(...turns: Turn[]) {
    this.#turns = turns;
  }
  get talks(): Talk[] {
    return this.asked.flatMap(({ talk }) => talk ?? []);
  }

  async #answer(asked: Asked, response: ServerResponse) {
    const talk = asked.url.pathname === "/v1/messages" ? new Talk(asked.body) : undefined;
    this.asked.push({ ...asked, talk });
    const refused = (status: number, type: string) =>
      json(response, status, { type: "error", error: { type, message: "No." }, request_id: "req_1" });
    if (asked.headers.authorization !== `Bearer ${this.key}`) return refused(401, "authentication_error");
    if (!talk) {
      const id = asked.url.pathname.split("/").at(-1);
      return json(response, 200, { type: "model", id, display_name: "Claude", created_at: "2026-11-24T00:00:00Z" });
    }
    const turn = this.#turns.shift();
    if (!turn) return refused(400, "invalid_request_error");
    let said: Said;
    try {
      said = await turn(talk);
    } catch (problem) {
      this.problems.push(problem);
      return refused(400, "invalid_request_error");
    }
    if ("status" in said) return refused(said.status, said.kind);
    json(response, 200, {
      id: "msg_1", type: "message", role: "assistant", container: null, context_management: null,
      stop_sequence: null, stop_details: null, model: talk.request.model, ...said,
      usage: {
        input_tokens: 1_000, output_tokens: 500, cache_read_input_tokens: 0, cache_creation_input_tokens: 0,
        cache_creation: null, inference_geo: null, iterations: null, server_tool_use: null,
        service_tier: "standard", speed: null, ...said.usage,
      },
    });
  }
}
