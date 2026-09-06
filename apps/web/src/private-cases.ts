import { z } from "zod";

export const principalSchema = z.object({ principal_id: z.string(), tenant_id: z.string().nullable(), roles: z.array(z.string()), permissions: z.array(z.string()), active: z.boolean() });
const noteSchema = z.object({ note_id: z.string(), body: z.string(), author_id: z.string(), created_at: z.string() });
export const caseSummarySchema = z.object({ case_id: z.string(), tenant_id: z.string(), title: z.string(), status: z.string(), version: z.number() });
export const caseSchema = caseSummarySchema.extend({ recent_notes: z.array(noteSchema), description: z.string().nullable() });
export const casePageSchema = z.object({ items: z.array(caseSummarySchema), next_cursor: z.string().nullable() });
export type SavedCase = z.infer<typeof caseSchema>;
export type CaseSummary = z.infer<typeof caseSummarySchema>;

export function safePrivateOrigin(url: string) {
  const origin = new URL(url);
  return origin.protocol === "https:" || (origin.protocol === "http:" && ["127.0.0.1", "localhost", "[::1]"].includes(origin.hostname));
}
export async function privateCaseRequest(token: string, path: string, body?: unknown, idempotency?: string): Promise<unknown> {
  if (!safePrivateOrigin(window.location.origin)) throw new Error("PRIVATE_TRANSPORT_REQUIRES_HTTPS_OR_LOOPBACK");
  const response = await fetch(`/api/cpdi-private?${new URLSearchParams({ path })}`, {
    method: body === undefined ? "GET" : "POST", credentials: "omit", cache: "no-store", redirect: "error",
    headers: { Authorization: `Bearer ${token}`, ...(body === undefined ? {} : { "Content-Type": "application/json", "Idempotency-Key": idempotency! }) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }), signal: AbortSignal.timeout(25_000),
  });
  const payload = await response.json();
  if (!response.ok) {
    const code = payload?.error?.code;
    throw new Error(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PRIVATE_HTTP_${response.status}`);
  }
  return payload;
}
