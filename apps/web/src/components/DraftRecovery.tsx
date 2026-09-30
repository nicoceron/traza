import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useBlocker } from "@tanstack/react-router";
import { canonicalJson } from "../opportunities";
import { draftIdFor, prepareDraftCommand, readDraft, reconcileDraftCommand, sendDraftCommand, type DraftMarker, type DraftRecord, type DraftScope, type DraftTarget } from "../drafts";
import { CoverageNotice } from "./ui";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogTitle } from "./ui/dialog";

export type DraftStatus = "disabled" | "checking" | "idle" | "found" | "saving" | "saved" | "uncertain" | "session" | "too_large" | "limit" | "conflict" | "failed";
export type ServerDraft = {
  status: DraftStatus; existing: DraftRecord | null; savedAt: string | null; synced: boolean; busy: boolean;
  adopt: () => DraftRecord | null; discard: () => Promise<boolean>; retry: () => void;
};
const SESSION = /^(?:PRIVATE_BEARER_REQUIRED|BEARER_REQUIRED|UNAUTHORIZED|SESSION_INVALID|PRIVATE_HTTP_401|PRINCIPAL_INACTIVE)$/;
export const AUTOSAVE_MS = 1500;

/** Debounced server autosave for one exact target; an existing draft blocks editing until resolved. */
export function useServerDraft({ token, scope: rawScope, target, payload, dirty, baseRevision, enabled }: { token: string; scope: DraftScope; target: DraftTarget | null; payload: Record<string, unknown>; dirty: boolean; baseRevision: number | null; enabled: boolean }): ServerDraft {
  const scope = useMemo(() => ({ tenant: rawScope.tenant, actor: rawScope.actor }), [rawScope.tenant, rawScope.actor]);
  const [status, setStatus] = useState<DraftStatus>("disabled");
  const [existing, setExisting] = useState<DraftRecord | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [draftId, setDraftId] = useState("");
  const [busy, setBusy] = useState(false);
  const version = useRef<number | null>(null), saved = useRef<string | null>(null), marker = useRef<DraftMarker | null>(null);
  const inflight = useRef(false), again = useRef(false), timer = useRef<ReturnType<typeof setTimeout> | null>(null), epoch = useRef(0);
  const current = useRef({ payload, baseRevision, dirty, target });
  current.current = { payload, baseRevision, dirty, target };
  const payloadKey = canonicalJson(payload), targetKey = target ? canonicalJson(target) : "";
  const remember = (value: DraftMarker | null) => { marker.current = value; };
  useEffect(() => {
    const attempt = ++epoch.current;
    version.current = null; saved.current = null; marker.current = null; setExisting(null); setSavedAt(null); setDraftId("");
    if (!enabled || !target) { setStatus("disabled"); return; }
    setStatus("checking");
    void (async () => {
      try {
        const id = await draftIdFor(target); if (attempt !== epoch.current) return; setDraftId(id);
        const record = await readDraft(token, scope, id); if (attempt !== epoch.current) return;
        version.current = record?.version ?? 0;
        if (record) { setExisting(record); setStatus("found"); } else setStatus("idle");
      } catch (error) { if (attempt === epoch.current) setStatus(error instanceof Error && SESSION.test(error.message) ? "session" : "failed"); }
    })();
    return () => { epoch.current++; if (timer.current) clearTimeout(timer.current); };
  }, [enabled, targetKey, token, scope]);
  const flush = useCallback(async () => {
    const id = draftId, attempt = epoch.current, snapshot = current.current;
    if (!id || !snapshot.target || existing) return;
    if (inflight.current) { again.current = true; return; }
    const key = canonicalJson(snapshot.payload);
    if (!snapshot.dirty || key === saved.current) return;
    inflight.current = true; setBusy(true); setStatus("saving");
    try {
      if (marker.current) {
        // Finish the uncertain command exactly before sending newer content.
        const prior = marker.current;
        try { await reconcileDraftCommand(token, scope, prior, remember); }
        catch (error) { if (!(error instanceof Error && error.message === "DRAFT_OPERATION_NOT_FOUND")) throw error; await sendDraftCommand(token, scope, prior, remember); }
        version.current = null;
      }
      if (version.current === null) version.current = (await readDraft(token, scope, id))?.version ?? 0;
      const body = { target: snapshot.target, expected_version: version.current, base_revision: snapshot.target.kind === "case_revision" ? snapshot.baseRevision : null, payload: snapshot.payload };
      const prepared = await prepareDraftCommand(id, { action: "save", body }, null);
      const result = await sendDraftCommand(token, scope, prepared, remember);
      if (attempt !== epoch.current) return;
      version.current = result.receipt.version; saved.current = key; setSavedAt(result.receipt.recorded_at); setStatus("saved");
    } catch (error) {
      if (attempt !== epoch.current) return;
      const code = error instanceof Error ? error.message : "";
      if (code === "DRAFT_VERSION_CONFLICT") {
        const record = await readDraft(token, scope, id).catch(() => null);
        if (record && canonicalJson(record.payload) === key) { version.current = record.version; saved.current = key; setSavedAt(record.updated_at); setStatus("saved"); }
        else { version.current = record?.version ?? null; setExisting(record); setStatus(record ? "conflict" : "failed"); }
      } else setStatus(code === "DRAFT_TOO_LARGE" || code === "PRIVATE_BODY_BOUND" ? "too_large" : code === "DRAFT_LIMIT_REACHED" ? "limit" : SESSION.test(code) ? "session" : marker.current ? "uncertain" : "failed");
    } finally {
      inflight.current = false; if (attempt === epoch.current) setBusy(false);
      if (again.current && attempt === epoch.current) { again.current = false; timer.current = setTimeout(() => void flush(), 250); }
    }
  }, [draftId, existing, token, scope]);
  useEffect(() => {
    if (timer.current) clearTimeout(timer.current);
    if (!enabled || !draftId || existing || !dirty || payloadKey === saved.current || ["too_large", "limit", "session"].includes(status)) return;
    timer.current = setTimeout(() => void flush(), AUTOSAVE_MS);
    return () => { if (timer.current) clearTimeout(timer.current); };
  }, [payloadKey, dirty, enabled, draftId, existing, flush]); // Status is read, not a trigger: failures wait for an edit, reconnect or explicit retry.
  useEffect(() => {
    const online = () => { if (["uncertain", "failed", "session"].includes(status)) void flush(); };
    window.addEventListener("online", online); return () => window.removeEventListener("online", online);
  }, [status, flush]);
  const adopt = () => {
    const record = existing; if (!record) return null;
    // Adopting a draft from an older revision is an explicit rebase: the next autosave
    // stores it against the current revision instead of reopening the same conflict.
    const rebased = record.base_revision !== null && record.base_revision !== current.current.baseRevision;
    version.current = record.version; saved.current = rebased ? null : canonicalJson(record.payload); setExisting(null); setSavedAt(record.updated_at); setStatus(rebased ? "idle" : "saved");
    return record;
  };
  const discard = async () => {
    const id = draftId; const expected = existing?.version ?? version.current;
    if (!id) return true;
    if (!expected) { saved.current = null; setExisting(null); setStatus("idle"); return true; }
    setBusy(true);
    try {
      const prepared = await prepareDraftCommand(id, { action: "discard", body: { expected_version: expected } }, marker.current?.command.action === "discard" ? marker.current : null);
      await sendDraftCommand(token, scope, prepared, remember);
    } catch (error) {
      const code = error instanceof Error ? error.message : "";
      if (code === "DRAFT_VERSION_CONFLICT") { const record = await readDraft(token, scope, id).catch(() => null); version.current = record?.version ?? null; setExisting(record); setStatus(record ? "conflict" : "failed"); setBusy(false); return false; }
      if (code !== "DRAFT_NOT_FOUND") { setStatus(SESSION.test(code) ? "session" : "uncertain"); setBusy(false); return false; }
    }
    version.current = 0; saved.current = null; setExisting(null); setSavedAt(null); setStatus("idle"); setBusy(false);
    return true;
  };
  const synced = !dirty || (status === "saved" && saved.current === payloadKey);
  return { status, existing, savedAt, synced, busy, adopt, discard, retry: () => void flush() };
}

const statusText: Partial<Record<DraftStatus, string>> = {
  checking: "Buscando un borrador recuperable…",
  saving: "Guardando borrador privado en el servidor…",
  uncertain: "No se confirmó el último guardado del borrador. Se reintentará con la misma clave al recuperar la conexión; tus cambios siguen en pantalla.",
  session: "Tu sesión no está activa. Los cambios siguen en pantalla; vuelve a iniciar sesión para guardarlos como borrador.",
  too_large: "El borrador supera el tamaño recuperable (48 KiB). Guarda el caso para conservar estos cambios.",
  limit: "Tienes 50 borradores activos. Descarta uno antiguo para conservar este.",
  failed: "No se pudo guardar el borrador. Tus cambios siguen en pantalla.",
};
const when = (value: string | null) => value ? new Date(value).toLocaleString("es-CO") : "";

/** Recovery choices; a draft from another base revision is shown, never merged. */
export function DraftRecoveryPanel({ sync, currentRevision, differences, onRestore, disabled = false, children }: { sync: ServerDraft; currentRevision: number | null; differences?: string[] | undefined; onRestore: (record: DraftRecord) => void; disabled?: boolean; children?: ReactNode }) {
  const [message, setMessage] = useState("");
  const record = sync.existing;
  const status = statusText[sync.status];
  const stale = Boolean(record && currentRevision !== null && record.base_revision !== null && record.base_revision !== currentRevision);
  return <>
    {record ? <section className="draft-recovery" role="region" aria-label="Borrador recuperable">
      <strong>{sync.status === "conflict" ? "Otra ventana guardó un borrador distinto" : stale ? "El borrador se preparó sobre otra revisión" : "Hay un borrador recuperable"}</strong>
      <p>Guardado {when(record.updated_at)} · versión {record.version} · se elimina automáticamente {when(record.expires_at)}.</p>
      {stale ? <p>Se preparó sobre la revisión {record.base_revision}; el caso ahora está en la revisión {currentRevision}. No se combina automáticamente: al copiarlo reemplazas en el editor los campos de la revisión {currentRevision} y debes revisarlos antes de guardar.</p> : null}
      {differences?.length ? <p>Secciones distintas de la revisión actual: {differences.join(", ")}.</p> : differences ? <p>El borrador coincide con la revisión actual.</p> : null}
      <p>Mientras decides, la edición permanece bloqueada para no sobrescribir el borrador.</p>
      {children}
      <div className="action-row">
        <button type="button" className="button button-primary" disabled={disabled || sync.busy} onClick={() => { const value = sync.adopt(); if (value) onRestore(value); }}>{stale ? `Copiar borrador sobre la revisión ${currentRevision}` : "Restaurar borrador"}</button>
        <button type="button" className="button button-secondary" disabled={disabled || sync.busy} onClick={() => { setMessage(""); void sync.discard().then(done => setMessage(done ? "Borrador descartado." : "No se confirmó el descarte; revisa el estado e inténtalo de nuevo.")); }}>Descartar borrador</button>
      </div>
    </section> : null}
    {status ? <p className={`draft-status${["uncertain", "session", "too_large", "limit", "failed"].includes(sync.status) ? " draft-status-warning" : ""}`} role="status">{status}{["uncertain", "failed"].includes(sync.status) ? <> <button type="button" className="button button-secondary" disabled={sync.busy} onClick={sync.retry}>Reintentar ahora</button></> : null}</p> : sync.status === "saved" && sync.savedAt ? <p className="draft-status" role="status">Borrador privado guardado ({when(sync.savedAt)}); no modifica nada hasta que guardes.</p> : null}
    {message ? <p role="status">{message}</p> : null}
    {sync.status === "failed" && !record ? <CoverageNotice>Los borradores del servidor no están disponibles ahora. Guarda el caso para conservar los cambios.</CoverageNotice> : null}
  </>;
}

/**
 * Leave guard for unsaved case edits (TanStack Router blocker). In-app navigation asks;
 * reload/close warns only while the latest edits are not yet in a server draft.
 */
export function UnsavedChangesGuard({ dirty, sync, busy = false, subject = "el caso" }: { dirty: boolean; sync: ServerDraft; busy?: boolean; subject?: string }) {
  const state = useRef({ dirty, synced: sync.synced }); state.current = { dirty, synced: sync.synced };
  const shouldBlock = useCallback(() => state.current.dirty, []);
  const shouldWarnUnload = useCallback(() => state.current.dirty && !state.current.synced, []);
  const leave = useBlocker({ shouldBlockFn: shouldBlock, enableBeforeUnload: shouldWarnUnload, withResolver: true });
  return <Dialog open={leave.status === "blocked"} onOpenChange={isOpen => { if (!isOpen && leave.status === "blocked") leave.reset(); }}>
    <DialogContent showCloseButton={false}>
      <DialogTitle>Hay cambios sin guardar en {subject}</DialogTitle>
      <DialogDescription>{sync.synced ? "Se conserva un borrador privado en el servidor. Al volver podrás restaurarlo o descartarlo; nada cambia hasta que guardes." : "Los últimos cambios todavía no están en un borrador del servidor. Si sales ahora se perderán."}</DialogDescription>
      <DialogFooter>
        <button type="button" className="button button-secondary" autoFocus onClick={() => { if (leave.status === "blocked") leave.reset(); }}>Permanecer</button>
        <button type="button" className="button button-secondary" disabled={sync.busy} onClick={() => { if (leave.status !== "blocked") return; void sync.discard().then(done => { if (done && leave.status === "blocked") leave.proceed(); }); }}>Descartar borrador y salir</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={() => { if (leave.status === "blocked") leave.proceed(); }}>{sync.synced ? "Salir y conservar el borrador" : "Salir sin guardar"}</button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}
