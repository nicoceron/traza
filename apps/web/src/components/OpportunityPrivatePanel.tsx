import { usePrivateWorkspace } from "./PrivateWorkspace";
import { WorkflowWorkspace } from "./WorkflowWorkspace";
import { useEffect, useRef, useState } from "react";
import { principalSchema, privateCaseRequest, safePrivateOrigin } from "../private-cases";
import { pendingOpportunity, type OperationMarker } from "../opportunity-operation";
import { canonicalJson, readOpportunity, type OpportunityEvidence, type SaveOpportunity } from "../opportunities";
import { OpportunityEvidenceView } from "./BuyerEvidence";
import { CoverageNotice, Panel } from "./ui";

export function privateOperationError(error: unknown): string {
  const code = error instanceof Error ? error.message : "PRIVATE_OPERATION_FAILED";
  if (/404|NOT_FOUND/.test(code)) return "Todavía no se encontró la operación o el caso en este cliente. Un POST demorado aún podría terminar: se conserva la clave pendiente; no se creará otro caso.";
  if (/401|403|UNAUTHORIZED|FORBIDDEN|PERMISSION/.test(code)) return "Credencial no autorizada o sin permisos para este cliente. No se ha confirmado el guardado; conserva la operación pendiente.";
  return /^[A-Z][A-Z_0-9]{1,100}$/.test(code) ? code : "PRIVATE_OPERATION_FAILED";
}

export function OpportunityPrivatePanel({ draft, initialCaseId = "" }: { draft?: SaveOpportunity | undefined; initialCaseId?: string }) {
  const workspace = usePrivateWorkspace();
  const [credential, setCredential] = useState("");
  const token = useRef("");
  const [tenant, setTenant] = useState("");
  const [canWrite, setCanWrite] = useState(false);
  const [marker, setMarker] = useState<OperationMarker | null>(null);
  const [storageError, setStorageError] = useState("");
  const [caseId, setCaseId] = useState(initialCaseId);
  const [evidence, setEvidence] = useState<OpportunityEvidence | null>(null);
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  const epoch = useRef(0);
  const [error, setError] = useState("");
  const safe = typeof window !== "undefined" && safePrivateOrigin(window.location.origin) && Boolean(globalThis.crypto?.subtle);
  const alreadySaved = Boolean(evidence && draft && canonicalJson(evidence.intent) === canonicalJson(draft));
  const refreshMarker = () => {
    try { setMarker(pendingOpportunity().marker()); setStorageError(""); }
    catch { setStorageError("No se puede leer el marcador seguro de operación. Guardado bloqueado; no borres el almacenamiento para reintentar una operación incierta."); }
  };
  useEffect(() => { refreshMarker(); return () => { epoch.current++; token.current = ""; }; }, []);
  const operate = async (work: (session: number) => Promise<void>) => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    const session = epoch.current;
    try { await work(session); } catch (failure) { if (session === epoch.current) setError(privateOperationError(failure)); }
    finally { lock.current = false; if (session === epoch.current) { setBusy(false); refreshMarker(); } }
  };
  const connect = () => operate(async session => {
    const candidate = credential.trim();
    const identity = principalSchema.parse(await privateCaseRequest(candidate, "/v1/me"));
    if (!identity.active || !identity.tenant_id) throw new Error("TENANT_REQUIRED");
    if (session !== epoch.current) return;
    await workspace.connect(candidate);
    token.current = candidate; setCredential(""); setTenant(identity.tenant_id);
    setCanWrite(identity.permissions.includes("*") || ["case:create", "case:write"].every(permission => identity.permissions.includes(permission)));
  });
  const save = () => operate(async session => {
    if (!canWrite) throw new Error("PRIVATE_PERMISSION_REQUIRED");
    const operation = pendingOpportunity();
    const result = await operation.save(token.current, tenant, operation.hasRequest(tenant) ? undefined : draft);
    if (session === epoch.current) { setEvidence(result); setCaseId(result.case_id); }
  });
  const reconcile = () => operate(async session => {
    const result = await pendingOpportunity().reconcile(token.current, tenant);
    if (session === epoch.current) { setEvidence(result); setCaseId(result.case_id); }
  });
  const open = () => operate(async session => {
    setEvidence(null);
    const result = await readOpportunity(token.current, tenant, caseId.trim());
    if (session === epoch.current) setEvidence(result);
  });
  return <section className="stack">
    <Panel title="Caso de oportunidad · espacio privado" subtitle="Guardar es una acción explícita del cliente. La consulta pública no transmite especificación ni nota.">
      {!safe ? <CoverageNotice>Credenciales y guardado disponibles solo por HTTPS o localhost, con verificación criptográfica. No envíes credenciales por HTTP a una IP LAN.</CoverageNotice> : null}
      {storageError ? <p role="alert">{storageError}</p> : null}
      {marker ? <CoverageNotice>Hay una operación pendiente. Reconcíliala antes de crear otra. Tras recargar se conserva solo la clave y el digest, no el texto privado. Un 404 no demuestra que el guardado no vaya a terminar.</CoverageNotice> : null}
      {!tenant ? <form className="case-search" onSubmit={event => { event.preventDefault(); void connect(); }}>
        <label>Credencial privada de cliente<input type="password" autoComplete="off" required value={credential} onChange={event => setCredential(event.target.value)} disabled={busy || !safe} /></label>
        <button className="button button-secondary" disabled={busy || !safe}>Conectar espacio privado</button>
        <p>Solo memoria; nunca URL, cookies ni almacenamiento del navegador. Especificación y nota tampoco se guardan en sessionStorage.</p>
      </form> : <>
        <p>Cliente: {tenant} · {canWrite ? "Permiso de creación y escritura" : "Acceso sin permiso de creación"}.</p>
        <button type="button" className="button button-secondary" disabled={busy} onClick={() => { epoch.current++; token.current = ""; workspace.disconnect(); pendingOpportunity().forgetPrivateText(); setTenant(""); setCanWrite(false); setEvidence(null); setError(""); }}>Cerrar acceso privado</button>
        <div className="action-row">
          {marker ? <button className="button button-secondary" disabled={busy || Boolean(storageError)} onClick={() => void reconcile()}>Reconciliar operación guardada</button> : null}
          {canWrite && (draft || marker) ? <button className="button button-primary" disabled={busy || alreadySaved || Boolean(storageError) || (!draft && !pendingOpportunity().hasRequest(tenant))} onClick={() => void save()}>{alreadySaved ? "Selección guardada y verificada" : marker ? "Reintentar exactamente con la misma clave" : "Guardar selección y verificar persistencia"}</button> : null}
        </div>
        {marker ? <p>Si se perdió el texto al recargar, reconstruye exactamente la misma selección, título, oferta y texto privado: un digest distinto bloqueará el reintento. También puedes reconciliar sin reconstruir el formulario.</p> : !draft ? <p>Para crear, completa el formulario y selecciona entre 1 y 10 observaciones en Encontrar clientes.</p> : null}
        <form className="case-search" onSubmit={event => { event.preventDefault(); void open(); }}><label>ID del caso para reabrir evidencia<input value={caseId} maxLength={300} required onChange={event => { setCaseId(event.target.value); setEvidence(null); }} disabled={busy} /></label><button className="button button-secondary" disabled={busy}>Reabrir evidencia de oportunidad</button></form>
      </>}
      {busy ? <p role="status">Verificando operación privada… No inicies otro guardado.</p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </Panel>
    {evidence && tenant ? <><OpportunityEvidenceView evidence={evidence} /><details className="panel"><summary>Iniciar calificación comercial y tareas</summary><WorkflowWorkspace showAccess={false} draft={{ kind: "opportunity", opportunityCaseId: evidence.case_id, title: evidence.intent.title }} /></details></> : null}
  </section>;
}
