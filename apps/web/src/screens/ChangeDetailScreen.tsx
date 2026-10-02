import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useRef } from "react";
import { changeRoutePath, validChangeAddress } from "../change-links";
import { ChangeDetailWorkspace } from "../components/ChangeDetailWorkspace";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { EmptyState, PageIntro } from "../components/ui";

const route = getRouteApi(changeRoutePath);
export function ChangeDetailScreen() {
  const { workspaceId, changeId } = route.useParams();
  return <ChangeDetailAccess workspaceId={workspaceId} changeId={changeId} />;
}
export function ChangeDetailAccess({ workspaceId, changeId }: { workspaceId: string; changeId: string }) {
  const heading = useRef<HTMLDivElement>(null);
  useEffect(() => { heading.current?.focus(); }, [workspaceId, changeId]);
  const { session } = usePrivateWorkspace();
  const valid = validChangeAddress(workspaceId, changeId);
  const matching = session?.principal.tenant_id === workspaceId;
  return <>
    <div ref={heading} tabIndex={-1} aria-label="Detalle del cambio"><PageIntro eyebrow="Seguimiento privado" title="Revisar cambio" description="Evidencia antes y después, responsable e historial conservado. La dirección requiere acceso actual al espacio y al caso." actions={<Link className="button button-secondary" to="/work" search={{ tab: "changes" }}>Volver al buzón de cambios</Link>} /></div>
    <PrivateWorkspaceAccess />
    {!valid ? <EmptyState title="Dirección de cambio no válida" detail="La dirección debe incluir identificadores completos del espacio y del cambio." /> : !session ? <EmptyState title="Inicia sesión para abrir este cambio" detail="La dirección se conserva mientras conectas tu espacio. Ningún contenido privado se consulta sin sesión." /> : !matching ? <EmptyState title="Este enlace pertenece a otro espacio" detail="Cierra este acceso y conecta el espacio indicado por el enlace. No se consultó el cambio con la sesión actual." /> :
      <ChangeDetailWorkspace key={JSON.stringify([workspaceId, changeId, session.principal.principal_id, session.token, session.expiresAt])} token={session.token} scope={{ tenant: workspaceId, principal: session.principal.principal_id }} changeId={changeId} webhookManager={session.principal.permissions.some(value => value === "*" || value === "webhook:manage")} writable={session.principal.permissions.some(value => value === "*" || value === "case:write")} />}
  </>;
}
