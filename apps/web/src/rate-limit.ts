import { CpdiApiError } from "../../web-contract/client/index.js";

/**
 * HTTP 429 from the edge (Traefik, plain text) or from the API (JSON envelope):
 * this visitor sent too many requests. Both carry `Retry-After` in seconds; the
 * API also states it as `details.retry_after_seconds`.
 */
export const RATE_LIMITED = "RATE_LIMITED";

export class RateLimitedError extends Error {
  readonly code = RATE_LIMITED;
  constructor(readonly retryAfterSeconds: number | null) {
    // The message stays a code so code-only consumers keep a safe, stable value.
    super(RATE_LIMITED);
    this.name = "RateLimitedError";
  }
}

/** Delay-seconds only; an HTTP-date or anything else means "unknown". */
export function retryAfterSeconds(value: string | null | undefined): number | null {
  const text = value?.trim() ?? "";
  return /^[0-9]{1,6}$/.test(text) ? Math.max(1, Number(text)) : null;
}

export function rateLimitMessage(seconds: number | null): string {
  const wait = seconds === null ? "en unos segundos" : seconds === 1 ? "en 1 segundo" : `en ${seconds} segundos`;
  return `Demasiadas solicitudes desde tu conexión. Intenta de nuevo ${wait}.`;
}

/** The error to raise for a 429 response, or null for any other status. */
export function rateLimitedError(response: Response): RateLimitedError | null {
  return response.status === 429 ? new RateLimitedError(retryAfterSeconds(response.headers.get("retry-after"))) : null;
}

/** The sentence to show for a rate-limited failure, or null when it was not one. */
export function rateLimitDetail(error: unknown): string | null {
  if (error instanceof RateLimitedError) return rateLimitMessage(error.retryAfterSeconds);
  if (error instanceof CpdiApiError && error.status === 429) {
    const seconds = error.envelope?.error.details?.retry_after_seconds;
    return rateLimitMessage(typeof seconds === "number" && Number.isInteger(seconds) && seconds > 0 ? seconds : null);
  }
  return null;
}

/**
 * The edge answers 429 in plain text; give the typed API client the same error
 * envelope the API would send, so its callers see one rate-limit contract.
 */
export async function edgeLimitAsEnvelope(response: Response): Promise<Response> {
  if (response.status !== 429 || (response.headers.get("content-type") ?? "").includes("application/json")) return response;
  const seconds = retryAfterSeconds(response.headers.get("retry-after"));
  await response.body?.cancel().catch(() => undefined);
  const envelope = {
    contract_version: "1.0",
    trace_id: "trace-edge-rate-limit",
    error: { code: RATE_LIMITED, safe_message: rateLimitMessage(seconds), retryable: true, field: null, details: seconds === null ? {} : { retry_after_seconds: seconds } },
  };
  return new Response(JSON.stringify(envelope), {
    status: 429,
    headers: { "Content-Type": "application/json", ...(seconds === null ? {} : { "Retry-After": String(seconds) }) },
  });
}
