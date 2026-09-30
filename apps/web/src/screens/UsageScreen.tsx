import { UsageWorkspace } from "../components/UsageWorkspace";
import { PageIntro } from "../components/ui";

export function UsageScreen() {
  return <><PageIntro eyebrow="Administración del espacio" title="Uso y presupuesto" description="Unidades medidas por flujo, fuente y credencial, con reintentos, cancelaciones y trabajo parcial separados. Los límites se aplican antes de iniciar cada ejecución." /><UsageWorkspace /></>;
}
