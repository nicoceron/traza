import { SourceOperationsWorkspace } from "../components/SourceOperationsWorkspace";
import { PageIntro } from "../components/ui";

export function SourceOperationsScreen() {
  return <><PageIntro eyebrow="Administración de la plataforma" title="Operación de fuentes" description="Historial de ejecución, controles de esquema, significado, frescura y presupuesto por capacidad, con cuarentena, retiro y restablecimiento motivados." /><SourceOperationsWorkspace /></>;
}
