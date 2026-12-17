import { useEffect, useState } from "react";
import { Link } from "@tanstack/react-router";
import { useSubscription } from "./Subscription";
import { changeWorkspaceMember, inviteWorkspaceMember, revokeWorkspaceInvite, workspaceInvites, workspaceMembers, type Member } from "../customer-auth";

const roleNames: Record<Member["role"], string> = { workspace_admin: "Administrador del espacio", analyst: "Analista", reviewer: "Revisor", viewer: "Consulta" };
type Invite = Awaited<ReturnType<typeof workspaceInvites>>[number];

function MemberRow({ member, changed }: { member: Member; changed: () => void }) {
  const [role, setRole] = useState(member.role);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save(active: boolean) {
    setBusy(true); setError("");
    try { await changeWorkspaceMember(member, role, active); changed(); }
    catch { setError("No se pudo guardar. Comprueba los permisos, recarga y conserva al menos un administrador."); }
    finally { setBusy(false); }
  }
  return <li><p>{member.email} · {member.active ? "Activo" : "Revocado"}</p>
    <label>Rol de {member.email}<select value={role} disabled={busy} onChange={event => setRole(event.target.value as Member["role"])}>{Object.entries(roleNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <button className="button button-secondary" disabled={busy || role === member.role} onClick={() => void save(member.active)}>Guardar rol</button>{" "}
    <button className="button button-secondary" disabled={busy} onClick={() => void save(!member.active)}>{member.active ? "Revocar acceso" : "Restaurar acceso"}</button>
    {error ? <p role="alert">{error}</p> : null}
  </li>;
}

export function MembershipSettings() {
  const { session, status, canEdit: canInvite } = useSubscription();
  const [members, setMembers] = useState<Member[]>([]);
  const [invites, setInvites] = useState<Invite[]>([]);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Member["role"]>("viewer");
  const [link, setLink] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [memberOffset, setMemberOffset] = useState(0);
  const [inviteOffset, setInviteOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const refresh = () => setRevision(value => value + 1);
  useEffect(() => {
    let current = true;
    setLoading(true);
    void Promise.all([workspaceMembers(memberOffset), workspaceInvites(inviteOffset)]).then(([nextMembers, nextInvites]) => {
      if (current) { setMembers(nextMembers); setInvites(nextInvites); setError(""); }
    }).catch(() => { if (current) setError("No se pudo cargar la administración de miembros."); }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [revision, memberOffset, inviteOffset]);
  return <section aria-label="Miembros y acceso">
    <h3>Miembros y acceso</h3><p>Los cambios de rol y las revocaciones cierran las sesiones activas de esa persona.</p>
    {canInvite ? <form className="case-search" onSubmit={event => {
      event.preventDefault(); setBusy(true); setError(""); setLink("");
      void inviteWorkspaceMember(email, role).then(result => {
        setLink(`${window.location.origin}/cases#invite=${encodeURIComponent(result.token)}`); setEmail(""); setInviteOffset(0); refresh();
      }).catch(() => setError("No se pudo crear la invitación. Si ya existe una pendiente, revócala antes de emitir otra.")).finally(() => setBusy(false));
    }}>
      <label>Correo de la persona invitada<input type="email" value={email} onChange={event => setEmail(event.target.value)} required autoComplete="off" maxLength={254} /></label>
      <label>Rol<select value={role} onChange={event => setRole(event.target.value as Member["role"])}>{Object.entries(roleNames).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      <button className="button button-primary" disabled={busy}>Crear invitación de 72 horas</button>
    </form> : status.data?.access === false ? <p>Para invitar a tu equipo necesitas una suscripción activa. <Link to="/suscripcion">Ver suscripción</Link></p> : null}
    {link ? <div><p>Comparte este enlace únicamente con la persona invitada. No se vuelve a mostrar al cerrar esta pantalla.</p><label>Enlace de invitación<input readOnly value={link} /></label><button className="button button-secondary" onClick={() => setLink("")}>Ocultar enlace</button></div> : null}
    {error ? <p role="alert">{error}</p> : null}
    {loading ? <p role="status">Cargando miembros e invitaciones…</p> : null}
    <h4>Personas · página {Math.floor(memberOffset / 50) + 1}</h4>
    <ul aria-busy={loading}>{members.map(member =>
      status.data?.owner && member.principal_id === session?.principal.principal_id
        ? <li key={member.principal_id}>{member.email} · Propietario de la organización</li>
        : <MemberRow key={`${member.principal_id}-${member.version}`} member={member} changed={refresh} />
    )}</ul>
    <div className="action-row"><button className="button button-secondary" disabled={loading || memberOffset === 0} onClick={() => setMemberOffset(value => Math.max(0, value - 50))}>Personas anteriores</button><button className="button button-secondary" disabled={loading || members.length < 50 || memberOffset >= 100_000} onClick={() => setMemberOffset(value => value + 50)}>Más personas</button></div>
    <h4>Invitaciones · página {Math.floor(inviteOffset / 50) + 1}</h4><ul aria-busy={loading}>{invites.map(invite => <li key={invite.invite_id}>{invite.email} · {roleNames[invite.role]} · {invite.accepted_at ? "Aceptada" : invite.revoked_at ? "Revocada" : Date.parse(invite.expires_at) <= Date.now() ? "Vencida" : "Pendiente"} · Vence {new Date(invite.expires_at).toLocaleString("es-CO")}{!invite.accepted_at && !invite.revoked_at ? <button className="button button-secondary" disabled={busy || loading} onClick={() => {
      setBusy(true); void revokeWorkspaceInvite(invite.invite_id).then(refresh).catch(() => setError("No se pudo revocar la invitación.")).finally(() => setBusy(false));
    }}>Revocar invitación</button> : null}</li>)}</ul>
    <div className="action-row"><button className="button button-secondary" disabled={loading || inviteOffset === 0} onClick={() => setInviteOffset(value => Math.max(0, value - 50))}>Invitaciones anteriores</button><button className="button button-secondary" disabled={loading || invites.length < 50 || inviteOffset >= 100_000} onClick={() => setInviteOffset(value => value + 50)}>Más invitaciones</button></div>
  </section>;
}
