import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { RepeatedWorkWorkspace } from "../components/RepeatedWorkWorkspace";
import { RepeatedSelection } from "../components/RepeatedSelection";
import { PrivateWorkspaceAccess, usePrivateWorkspace } from "../components/PrivateWorkspace";
import { PageIntro } from "../components/ui";

const route = getRouteApi("/work");
export function RepeatedWorkScreen() {
  const navigate = useNavigate(), selection = route.useSearch();
  const { session } = usePrivateWorkspace();
  const onOpenCase = (caseId: string) => { void navigate({ to: "/cases/$caseId", params: { caseId } }); };
  const selected = Boolean(selection.batch || selection.watch || selection.invalid);
  return <><PageIntro eyebrow="Seguimiento privado" title="Trabajo recurrente" description="Organiza relaciones, prepara revisiones por lote y consulta cambios de evidencia con responsables y recibos." />
    {selected ? !session ? <PrivateWorkspaceAccess /> : selection.invalid || selection.tenant !== session.principal.tenant_id ? <p role="alert">La dirección no corresponde a una ejecución de la organización activa.</p> : <RepeatedSelection key={JSON.stringify([session.principal, session.token, session.expiresAt, selection])} token={session.token} scope={{ tenant: session.principal.tenant_id!, principal: session.principal.principal_id }} selection={selection} onOpenCase={onOpenCase} /> : <RepeatedWorkWorkspace key={selection.tab ?? "portfolios"} initialTab={selection.tab ?? "portfolios"} onOpenCase={onOpenCase} />}
  </>;
}
