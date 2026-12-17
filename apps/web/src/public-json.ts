import { rateLimitedError } from "./rate-limit";

/** Transport only: each consumer must validate its own producer contract. */
export async function publicJsonRead(path: string, parameters: Record<string, string>, signal?: AbortSignal): Promise<unknown> {
  const response = await fetch(`/api/cpdi-public?${new URLSearchParams({ path, ...parameters })}`, { ...(signal ? { signal } : {}), ...(path === "/v1/buyer-discovery" ? { cache: "no-store" as const } : {}), credentials: "omit", redirect: "error", headers: { Accept: "application/json" } });
  // The edge's 429 is plain text: read its delay before expecting JSON.
  const limited = rateLimitedError(response);
  if (limited) throw limited;
  const result = await response.json();
  if (!response.ok) {
    const code = result?.error?.code;
    throw new Error(typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code) ? code : `PUBLIC_HTTP_${response.status}`);
  }
  return result;
}
