import { PolicyWorkspace } from "../components/PolicyWorkspace";
import { PageIntro } from "../components/ui";

export function PolicyScreen() {
  return <><PageIntro eyebrow="Espacio privado" title="Políticas de revisión" description="Publica verificaciones, vigencia y reglas de revisión para fijarlas en cada caso." /><PolicyWorkspace /></>;
}
