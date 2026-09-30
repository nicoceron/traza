import { useNavigate } from "@tanstack/react-router";
import { RepeatedWorkWorkspace } from "../components/RepeatedWorkWorkspace";
import { PageIntro } from "../components/ui";

export function RepeatedWorkScreen() {
  const navigate = useNavigate();
  return <><PageIntro eyebrow="Seguimiento privado" title="Trabajo recurrente" description="Organiza relaciones, prepara revisiones por lote y consulta cambios de evidencia con responsables y recibos." /><RepeatedWorkWorkspace onOpenCase={caseId => { void navigate({ to: "/cases/$caseId", params: { caseId } }); }} /></>;
}
