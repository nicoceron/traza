import { SharedReportWorkspace } from "../components/LifecycleWorkspace";
import { PageIntro } from "../components/ui";

export function SharedReportScreen() {
  return <><PageIntro eyebrow="Informe compartido" title="Consultar informe" description="Accede únicamente a la versión y los archivos autorizados en este enlace." /><SharedReportWorkspace /></>;
}
