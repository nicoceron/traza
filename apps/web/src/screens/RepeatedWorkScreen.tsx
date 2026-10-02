import { getRouteApi, useNavigate } from "@tanstack/react-router";
import { RepeatedWorkWorkspace } from "../components/RepeatedWorkWorkspace";
import { PageIntro } from "../components/ui";

const route = getRouteApi("/work");
export function RepeatedWorkScreen() {
  const navigate = useNavigate();
  const { tab } = route.useSearch();
  return <><PageIntro eyebrow="Seguimiento privado" title="Trabajo recurrente" description="Organiza relaciones, prepara revisiones por lote y consulta cambios de evidencia con responsables y recibos." /><RepeatedWorkWorkspace key={tab ?? "portfolios"} initialTab={tab ?? "portfolios"} onOpenCase={caseId => { void navigate({ to: "/cases/$caseId", params: { caseId } }); }} /></>;
}
