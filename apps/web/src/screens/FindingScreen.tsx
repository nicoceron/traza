import { getRouteApi, Link } from "@tanstack/react-router";
import { useEffect, useRef } from "react";
import { findingRoutePath, validFindingAddress, type FindingSearch } from "../finding-links";
import { FindingWorkspace } from "../components/FindingWorkspace";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { EmptyState, PageIntro } from "../components/ui";

const route = getRouteApi(findingRoutePath);
export function FindingScreen() {
  const { workspaceId, caseId } = route.useParams();
  const search = route.useSearch();
  return <FindingAccess workspaceId={workspaceId} caseId={caseId} search={search} />;
}
export function FindingAccess({ workspaceId, caseId, search }: { workspaceId: string; caseId: string; search: FindingSearch }) {
  const heading = useRef<HTMLDivElement>(null);
  useEffect(() => { heading.current?.focus(); }, [workspaceId, caseId]);
  const { session } = usePrivateWorkspace();
  const valid = validFindingAddress(workspaceId, caseId);
  const matching = session?.principal.tenant_id === workspaceId;
  return <>
    <div ref={heading} tabIndex={-1} aria-label="Revisión de hallazgos"><PageIntro eyebrow="Revisión privada" title="Revisar hallazgo" description="Evidencia, identificadores, resultado de la fuente, razón y acciones permitidas para una coincidencia candidata. La dirección requiere acceso actual al espacio y al caso." actions={<Link className="button button-secondary" to="/review-queue">Volver a pendientes de revisión</Link>} /></div>
    <PrivateWorkspaceAccess />
    {!valid ? <EmptyState title="Dirección de hallazgo no válida" detail="La dirección debe incluir identificadores completos del espacio y del caso." /> : !session ? <EmptyState title="Inicia sesión para abrir este hallazgo" detail="La dirección se conserva mientras conectas tu espacio. Ningún contenido privado se consulta sin sesión." /> : !matching ? <EmptyState title="Este enlace pertenece a otro espacio" detail="Cierra este acceso y conecta el espacio indicado por el enlace. No se consultó el caso con la sesión actual." /> :
      <FindingWorkspace key={JSON.stringify([workspaceId, caseId, search.revision ?? null, search.check ?? null, session.principal.principal_id, session.token, session.expiresAt])} token={session.token} scope={{ tenant: workspaceId, actor: session.principal.principal_id, permissions: session.principal.permissions }} caseId={caseId} revision={search.revision} checkId={search.check} />}
  </>;
}
