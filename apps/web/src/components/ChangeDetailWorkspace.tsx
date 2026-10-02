import { useEffect, useRef, useState } from "react";
import { Link } from "@tanstack/react-router";
import { z } from "zod";
import { changeAccessFailure, readChangeDetail } from "../change-inbox";
import { PrivateRequestError, privateCaseRequest } from "../private-cases";
import { changeSchema, repeatLabels, repeatMutation, repeatPending, repeatReconcile, type Change, type RepeatScope } from "../repeated-work";
import { ChangeDeliveries } from "./ChangeDeliveries";
import { ChangeHistory } from "./ChangeHistory";
import { EmptyState, LoadingState, Panel } from "./ui";
import { WorkField } from "./WorkFields";

type View = { state: "loading" } | { state: "ready"; value: Change } | { state: "failed"; error: unknown };
type Command = { expected_version: number; state: "open" | "acknowledged"; owner: string; receipt: string };

export function ChangeReadFailure({ error, retry }: { error: unknown; retry: () => void }) {
  const status = error instanceof PrivateRequestError ? error.status : null;
  return <section className="stack" aria-label="Estado del cambio">
    {status === 404 ? <EmptyState title="Cambio no disponible" detail="No existe, dejó de estar disponible o tu acceso al caso está restringido. No se distingue entre esas situaciones." /> :
      <p role="alert">{status === 401 ? "La sesión ya no permite consultar este cambio. Vuelve a iniciar sesión." : status === 403 ? "Tu acceso actual no permite consultar este cambio. No se muestra contenido conservado." : "No se pudo verificar el cambio. Un fallo de conexión o integridad no significa que no exista."}</p>}
    <button className="button button-secondary" onClick={retry}>Volver a consultar el cambio</button>
  </section>;
}

export function ChangeEvidence({ value }: { value: Change }) {
  return <>
    <p><Link to="/cases/$caseId" params={{ caseId: value.case_id }}>Abrir caso afectado</Link> · revisiones {value.before.case_revision} → {value.after.case_revision}</p>
    <dl className="stack" aria-label="Comparación conservada">{([
      ["Agregados", value.added], ["Modificados", value.changed],
      ["Retirados en cobertura comparable completa", value.removed], ["Ausencia o alcance desconocido", value.unknown],
    ] as const).map(([label, values]) => <div key={label}><dt><strong>{label}</strong></dt><dd>{values.length ? values.join(", ") : "Ninguno"}</dd></div>)}</dl>
    <details><summary>Revisiones de fuente y evidencia de comparación</summary><pre className="work-json">{JSON.stringify({ before: value.before, after: value.after }, null, 2)}</pre></details>
  </>;
}

/** The route owner keys this component by tenant, actor, credential, expiry and ID. */
export function ChangeDetailWorkspace({ token, scope, changeId, writable, webhookManager = false }: { token: string; scope: RepeatScope; changeId: string; writable: boolean; webhookManager?: boolean }) {
  const [view, setView] = useState<View>({ state: "loading" });
  const [owner, setOwner] = useState(""), [receipt, setReceipt] = useState("");
  const [members, setMembers] = useState<string[] | null>(null), [memberError, setMemberError] = useState(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [pending, setPending] = useState(() => Boolean(repeatPending(scope))), [intent, setIntent] = useState<Command | null>(null);
  const alive = useRef(true), locked = useRef(false);
  const accept = (value: Change) => { setView({ state: "ready", value }); setOwner(value.owner); setReceipt(value.receipt ?? ""); };
  const refresh = async () => {
    if (locked.current) return;
    locked.current = true; setBusy(true); setView({ state: "loading" }); setError(""); setNotice(""); setMembers(null); setMemberError(false);
    try {
      const value = await readChangeDetail(token, scope, changeId);
      if (!alive.current) return;
      accept(value);
      if (writable) {
        try {
          const result = z.object({ items: z.array(z.object({ principal_id: z.string() })) }).parse(await privateCaseRequest(token, "/v1/workspace/members"));
          if (alive.current) setMembers(result.items.map(item => item.principal_id));
        } catch (failure) { if (alive.current) { if (changeAccessFailure(failure)) unavailable(failure); else setMemberError(true); } }
      }
    } catch (failure) { if (alive.current) setView({ state: "failed", error: failure }); }
    finally { locked.current = false; if (alive.current) setBusy(false); }
  };
  useEffect(() => { alive.current = true; void refresh(); return () => { alive.current = false; }; }, []);
  const unavailable = (failure: unknown) => { if (alive.current) { setView({ state: "failed", error: failure }); setReceipt(""); setOwner(""); setMembers(null); setNotice(""); setError(""); setIntent(null); } };
  const run = async (command?: Command) => {
    if (locked.current) return;
    locked.current = true; setBusy(true); setError(""); setNotice("");
    if (command) setIntent(command);
    try {
      const result = command
        ? await repeatMutation(token, scope, `/v1/changes/${changeId}`, command, changeSchema, () => alive.current)
        : await repeatReconcile(token, scope, () => alive.current);
      if (!alive.current) return;
      if (!("change_id" in result) || result.change_id !== changeId) {
        setNotice("Se recuperó la operación pendiente de otro registro. Puedes abrir Trabajo recurrente para consultarlo.");
      } else {
        const value = await readChangeDetail(token, scope, changeId);
        if (!alive.current) return;
        accept(value); setNotice("Revisión guardada; versión actual y evidencia conservada verificadas.");
      }
      setIntent(null);
    } catch (failure) {
      if (!alive.current) return;
      if (changeAccessFailure(failure)) unavailable(failure);
      if (failure instanceof Error && failure.message === "REPEAT_VERSION_CONFLICT") {
        setView({ state: "failed", error: failure }); setIntent(null);
        setError("El cambio tiene una versión más reciente. Vuelve a consultarlo antes de preparar otra revisión.");
      } else setError(failure instanceof Error && failure.message === "REPEAT_OPERATION_NOT_FOUND"
        ? "La operación todavía no está confirmada. Conservamos su clave. Recupera de nuevo o repite exactamente el mismo guardado si sigue disponible."
        : "No se pudo verificar el resultado. Una operación pendiente conserva su clave; recupérala antes de preparar otra revisión.");
    } finally { locked.current = false; if (alive.current) { setBusy(false); setPending(Boolean(repeatPending(scope))); } }
  };
  const value = view.state === "ready" ? view.value : null;
  const dirty = Boolean(value && (owner !== value.owner || receipt !== (value.receipt ?? "")));
  const save = (state: Command["state"]) => value && void run({ expected_version: value.version, state, owner, receipt });
  return <div className="stack min-w-0 [overflow-wrap:anywhere]">
    {pending ? <Panel title="Operación pendiente"><p>Se conserva solo la clave y la huella del comando para este actor y espacio. Recupera el resultado antes de iniciar otra revisión.</p><div className="action-row">
      <button className="button button-secondary" disabled={busy} onClick={() => void run()}>Recuperar operación</button>
      {intent ? <button className="button button-secondary" disabled={busy} onClick={() => void run(intent)}>Repetir el mismo guardado</button> : null}
    </div></Panel> : null}
    {error ? <p role="alert">{error}</p> : null}{notice ? <p role="status">{notice}</p> : null}
    {view.state === "loading" ? <LoadingState label="Verificando el cambio y su revisión conservada…" /> : null}
    {view.state === "failed" ? <ChangeReadFailure error={view.error} retry={() => void refresh()} /> : null}
    {value ? <>
      <Panel title={`${repeatLabels[value.kind]} · versión ${value.version}`} subtitle={`${repeatLabels[value.state]} · responsable ${value.owner}`}>
        <p>Identificador: <code>{value.change_id}</code>. Las ausencias parciales o fallas de fuente no prueban una eliminación.</p>
        <ChangeEvidence value={value} />
        <p>{value.acknowledged_by ? `Reconocido por ${value.acknowledged_by} · ${value.acknowledged_at}` : "Pendiente de revisión"}</p>
        <p>La constancia registra una revisión interna; no prueba envío ni entrega de una notificación externa.</p>
        {value.receipt ? <p>Constancia actual: {value.receipt}</p> : null}
        <button className="button button-secondary" disabled={busy || dirty} onClick={() => void refresh()}>Actualizar versión actual</button>
        {!writable ? <p>Acceso de consulta. Registrar una revisión requiere permiso de escritura sobre el caso.</p> : <form onSubmit={event => { event.preventDefault(); save(value.state === "open" ? "acknowledged" : "open"); }}>
          {memberError ? <p role="alert">No se pudieron verificar los responsables. Actualiza la versión actual para reintentar; la edición permanece deshabilitada.</p> : null}
          <fieldset className="work-form" disabled={busy || pending || !members}>
            <label className="work-field">Asignar a<select value={owner} onChange={event => setOwner(event.target.value)} required>
              {!members?.includes(owner) ? <option value={owner} disabled>{owner} · responsable no disponible</option> : null}
              {members?.map(member => <option key={member} value={member}>{member}</option>)}
            </select></label>
            <WorkField label="Constancia de revisión o motivo de reapertura" value={receipt} onChange={setReceipt} multiline required />
            <button className="button button-secondary" type="button" disabled={!receipt.trim()} onClick={() => save(value.state)}>Guardar asignación y constancia</button>
            <button className="button button-primary" disabled={!receipt.trim()}>{value.state === "open" ? "Reconocer cambio" : "Reabrir cambio"}</button>
            {dirty ? <button className="button button-secondary" type="button" onClick={() => accept(value)}>Descartar edición del cambio</button> : null}
          </fieldset>
        </form>}
      </Panel>
      <ChangeDeliveries token={token} scope={scope} changeId={value.change_id} caseId={value.case_id} manager={webhookManager} onUnavailable={unavailable} />
      <ChangeHistory key={`${value.change_id}:${value.version}`} token={token} scope={scope} changeId={value.change_id} caseId={value.case_id} onUnavailable={unavailable} />
    </> : null}
  </div>;
}
