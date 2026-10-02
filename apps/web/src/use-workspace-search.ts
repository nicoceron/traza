import { useEffect, useState } from "react";
import { usePrivateWorkspace } from "./components/PrivateWorkspace";
import { searchWorkspace, type WorkspaceSearch } from "./workspace-search";

export const SEARCH_DEBOUNCE_MS = 300;
type Session = ReturnType<typeof usePrivateWorkspace>["session"];
type Attempt = { query: string; session: Session; retry: number; state: "loading" | "ready" | "failed"; result: WorkspaceSearch | null };

/** Both search surfaces use the same request and render-time access boundary. */
export function useWorkspaceSearch(query: string, enabled = true) {
  const { session } = usePrivateWorkspace();
  const text = query.trim();
  const [retry, setRetry] = useState(0);
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const valid = enabled && text.length >= 2 && text.length <= 120;
  useEffect(() => {
    if (!valid) { setAttempt(null); return; }
    const abort = new AbortController();
    const scope = { query: text, session, retry };
    setAttempt({ ...scope, state: "loading", result: null });
    const timer = setTimeout(() => {
      void searchWorkspace(text, session, abort.signal).then(result => {
        if (!abort.signal.aborted) setAttempt({ ...scope, state: "ready", result });
      }).catch(() => {
        if (!abort.signal.aborted) setAttempt({ ...scope, state: "failed", result: null });
      });
    }, SEARCH_DEBOUNCE_MS);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [text, valid, session, retry]);
  // Cookie-backed sessions all have token="": session identity, not token alone,
  // prevents one actor's private results flashing during an access change.
  const current = valid && attempt?.query === text && attempt.session === session && attempt.retry === retry ? attempt : null;
  return { result: current?.result ?? null, state: valid ? current?.state ?? "loading" : "idle", retry: () => setRetry(value => value + 1) } as const;
}

export function searchScopeNote(query: string, state: string, result: WorkspaceSearch | null) {
  if (query.trim().length < 2) return "Escribe al menos dos caracteres para buscar.";
  if (state === "loading") return "Buscando por grupos acotados…";
  if (state === "failed") return "La búsqueda no respondió. No significa que no existan resultados.";
  return result?.scope === "private" ? "Incluye los casos que tu acceso permite ver." : result ? "Solo grupos públicos. Inicia sesión para buscar también en los casos de tu organización." : "";
}
