import { LifecycleWorkspace } from "../components/LifecycleWorkspace";
import { PageIntro } from "../components/ui";

export function LifecycleScreen() {
  return <><PageIntro eyebrow="Espacio privado" title="Retención y acceso a informes" description="Administra conservación, restricciones y enlaces a versiones exactas de los informes." /><LifecycleWorkspace /></>;
}
