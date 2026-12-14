import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { z } from "zod";
import { customerLoginEnabled, inviteSchema } from "../customer-auth";
import { privateCaseRequest, PrivateRequestError } from "../private-cases";
import { Panel } from "./ui";

const issued = z.strictObject({ invite: inviteSchema, token: z.string().regex(/^[A-Za-z0-9_-]{40,128}$/) });

export function OrganizationSetup({ token }: { token: string }) {
  const [tenant, setTenant] = useState("");
  const [email, setEmail] = useState("");
  const [replace, setReplace] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [result, setResult] = useState<z.infer<typeof issued> | null>(null);
  const access = useQuery({queryKey: ["customer-login-enabled"], queryFn: customerLoginEnabled, retry: false});
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname);
  const available = access.data === true && window.location.protocol === "https:";
  async function submit() {
    if (busy || result || (!available && !loopback)) return;
    setBusy(true); setMessage("");
    try {
      const recipient = email.trim().toLowerCase();
      const response = issued.parse(await privateCaseRequest(token, "/v1/identity/organizations", {
        tenant_id: tenant,
        administrator: { email: recipient, role: "workspace_admin", expires_in_hours: 72 },
        replace_pending: replace,
      }, crypto.randomUUID()));
      const {invite} = response;
      if (invite.tenant_id !== tenant || invite.email !== recipient || invite.role !== "workspace_admin"
          || invite.accepted_at || invite.revoked_at || !(Date.parse(invite.expires_at) > Date.now())) throw new Error("INVITE_INVALID");
      setResult(response);
    } catch (error) {
      setMessage(error instanceof PrivateRequestError && error.status === 409
        ? "La organización ya existe o no hay una invitación inicial pendiente para este operador y correo."
        : "No se confirmó la operación. Comprueba los datos y el estado del espacio antes de reemplazar una invitación.");
    } finally { setBusy(false); }
  }
  return <Panel title="Crear organización" subtitle="Acceso de operador. Crea un espacio independiente e invita a su primer administrador. No se envía correo.">
    {!available ? <p role="status">{loopback ? "Entorno local. Puedes probar la creación, pero el acceso de clientes requiere HTTPS y un proveedor de identidad." : "Verifica la configuración del inicio de sesión antes de incorporar clientes."}</p> : null}
    {result ? <div className="stack case-editor">
      <p role="status">Invitación creada para {result.invite.email} · {result.invite.tenant_id}. Vence el {new Date(result.invite.expires_at).toLocaleString("es-CO")}.</p>
      <label>Enlace del primer administrador<input readOnly autoComplete="off" value={window.location.origin + "/cases#invite=" + result.token} onFocus={event => event.target.select()} /></label>
      <p>El enlace es confidencial. Solo se muestra una vez. Compártelo únicamente con la persona indicada.</p>
      <button className="button button-secondary button-fit" onClick={() => {setResult(null); setTenant(""); setEmail(""); setReplace(false);}}>Ocultar y finalizar</button>
    </div> : <form className="stack case-editor" onSubmit={event => {event.preventDefault(); void submit();}}>
      <label>Identificador de organización<input required minLength={3} maxLength={63} pattern="[a-z][a-z0-9\-]{2,62}" title="Usa minúsculas, números y guiones. Empieza con una letra." autoComplete="off" disabled={busy} value={tenant} onChange={event => setTenant(event.target.value)} /></label>
      <label>Correo del primer administrador<input type="email" required maxLength={254} autoComplete="off" disabled={busy} value={email} onChange={event => setEmail(event.target.value)} /></label>
      <div className="action-row"><input id="replace-invite" type="checkbox" style={{width:"auto"}} checked={replace} disabled={busy} onChange={event => setReplace(event.target.checked)} /><label htmlFor="replace-invite">Reemplazar mi invitación inicial para este mismo correo e invalidar el enlace anterior</label></div>
      <button className="button button-primary button-fit" disabled={busy || (!available && !loopback)}>{replace ? "Reemplazar invitación pendiente" : "Crear espacio e invitación"}</button>
      {message ? <p role="alert">{message}</p> : null}
    </form>}
  </Panel>;
}
