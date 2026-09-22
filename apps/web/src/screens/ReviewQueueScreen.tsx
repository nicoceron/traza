import { ReviewQueueWorkspace } from "../components/ReviewQueueWorkspace";
import { PageIntro } from "../components/ui";

export function ReviewQueueScreen() {
  return <><PageIntro eyebrow="Espacio privado" title="Pendientes de revisión" description="Consulta casos y tareas asignadas, evidencia pendiente y vencimientos de tu organización." /><ReviewQueueWorkspace /></>;
}
