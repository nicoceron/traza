import { useSubscription } from "./Subscription";
import { Link } from "@tanstack/react-router";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "./PrivateWorkspace";
import { opportunityInitialContent } from "../workflows";
import { WorkflowWorkspace } from "./WorkflowWorkspace";
import { useEffect, useRef, useState } from "react";
import { safePrivateOrigin } from "../private-cases";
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
  const token = useRef(workspace.session?.token ?? "");
  const tenant = workspace.session?.principal.tenant_id ?? "";
  const permissions = workspace.session?.principal.permissions ?? [];
  const { canEdit } = useSubscription();
  const canWrite = canEdit && (permissions.includes("*") || ["case:create", "case:write"].every(permission => permissions.includes(permission)));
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
  useEffect(() => {
    epoch.current++; token.current = workspace.session?.token ?? "";
    lock.current = false; setBusy(false); setEvidence(null); setCaseId(initialCaseId); setError("");
    if (!workspace.session) pendingOpportunity().forgetPrivateText();
  }, [workspace.session]);
  const operate = async (work: (session: number) => Promise<void>) => {
    if (lock.current) return;
    lock.current = true; setBusy(true); setError("");
    const session = epoch.current;
    try { await work(session); } catch (failure) { if (session === epoch.current) setError(privateOperationError(failure)); }
    finally { if (session === epoch.current) { lock.current = false; setBusy(false); refreshMarker(); } }
  };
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
      <PrivateWorkspaceAccess />
      {tenant ? <>
        <p>Cliente: {tenant} · {canWrite ? "Permiso de creación y escritura" : "Acceso sin permiso de creación"}.</p>
        <div className="action-row">
          {marker ? <button className="button button-secondary" disabled={busy || Boolean(storageError)} onClick={() => void reconcile()}>Reconciliar operación guardada</button> : null}
          {canWrite && (draft || marker) ? <button className="button button-primary" disabled={busy || alreadySaved || Boolean(storageError) || (!draft && !pendingOpportunity().hasRequest(tenant))} onClick={() => void save()}>{alreadySaved ? "Selección guardada y verificada" : marker ? "Reintentar exactamente con la misma clave" : "Guardar selección y verificar persistencia"}</button> : null}
        </div>
        {marker ? <p>Si se perdió el texto al recargar, reconstruye exactamente la misma selección, título, oferta y texto privado: un digest distinto bloqueará el reintento. También puedes reconciliar sin reconstruir el formulario.</p> : !draft ? <p>Para crear, completa el formulario y selecciona entre 1 y 10 observaciones en Encontrar clientes.</p> : null}
        {evidence ? <div className="action-row">
          <Link className="button button-primary" to="/cases/$caseId" params={{caseId: evidence.case_id}}>Abrir caso y asignar seguimiento</Link>
          <Link className="button button-secondary" to="/cases">Biblioteca de casos</Link>
        </div> : null}
        <form className="case-search" onSubmit={event => { event.preventDefault(); void open(); }}><label>ID del caso para reabrir evidencia<input value={caseId} maxLength={300} required onChange={event => { setCaseId(event.target.value); setEvidence(null); }} disabled={busy} /></label><button className="button button-secondary" disabled={busy}>Reabrir evidencia de oportunidad</button></form>
      </> : null}
      {busy ? <p role="status">Verificando operación privada… No inicies otro guardado.</p> : null}
      {error ? <p role="alert">{error}</p> : null}
    </Panel>
    {evidence && tenant ? <><OpportunityEvidenceView evidence={evidence} /><details className="panel"><summary>Iniciar calificación comercial y tareas</summary><WorkflowWorkspace showAccess={false} draft={{ kind: "opportunity", opportunityCaseId: evidence.case_id, title: evidence.intent.title, content: opportunityInitialContent(evidence, workspace.session!.principal.principal_id) }} /></details></> : null}
  </section>;
}
