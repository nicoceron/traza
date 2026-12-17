import { rateLimitedError } from "./rate-limit";

function pause(seconds: number, signal?: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    signal?.throwIfAborted();
    const cancel = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", cancel);
      resolve();
    }, seconds * 1000);
    signal?.addEventListener("abort", cancel, { once: true });
  });
}

/** Transport only: each consumer must validate its own producer contract. */
export async function publicJsonRead(
  path: string,
  parameters: Record<string, string>,
  signal?: AbortSignal,
  progress?: (message: string) => void,
): Promise<unknown> {
  const buyer = path === "/v1/buyer-discovery";
  const url = `/api/cpdi-public?${new URLSearchParams({ path, ...parameters })}`;
  const headers = new Headers({ Accept: "application/json" });
  if (buyer && progress) headers.set("Prefer", "respond-async");
  const options: RequestInit = {
    headers,
    credentials: "omit",
    redirect: "error",
    ...(buyer ? { cache: "no-store" as const } : {}),
  };
  let retried = false;
  try {
    for (;;) {
      const response = await fetch(url, { ...options, ...(signal ? { signal } : {}) });
      const limited = rateLimitedError(response);
      if (limited) throw limited;
      const result = await response.json();
      if (buyer && progress && response.status === 202) {
        const { ticket, ahead, retrySeconds } = result;
        if (
          !/^[0-9a-f-]{36}$/.test(ticket) ||
          !Number.isInteger(ahead) ||
          ahead < 1 ||
          !Number.isInteger(retrySeconds) ||
          retrySeconds < 1 ||
          retrySeconds > 45
        )
          throw new Error("BUYER_RESPONSE_INVALID");
        headers.set("X-Traza-Queue", ticket);
        progress(
          `Consultas por delante: ${ahead}. Mantén esta pestaña abierta. La búsqueda continuará automáticamente.`,
        );
        await pause(retrySeconds + Math.random() * 0.4, signal);
        continue;
      }
      headers.delete("X-Traza-Queue");
      if (!response.ok) {
        const code = result?.error?.code;
        if (
          buyer &&
          progress &&
          !retried &&
          response.status === 503 &&
          code === "BUYER_SOURCE_TIMEOUT"
        ) {
          retried = true;
          progress("SECOP tardó demasiado. Volveremos a consultar en un minuto.");
          await pause(65, signal);
          progress("Consultando SECOP de nuevo…");
          continue;
        }
        throw new Error(
          typeof code === "string" && /^[A-Z][A-Z_0-9]{1,80}$/.test(code)
            ? code
            : `PUBLIC_HTTP_${response.status}`,
        );
      }
      return result;
    }
  } finally {
    if (headers.has("X-Traza-Queue")) {
      headers.set("X-Traza-Cancel", "1");
      void fetch(url, { ...options, keepalive: true }).catch(() => {});
    }
  }
}
