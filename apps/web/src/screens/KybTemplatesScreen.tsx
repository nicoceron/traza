import { KybTemplateWorkspace } from "../components/KybTemplateWorkspace";
import { PageIntro } from "../components/ui";

export function KybTemplatesScreen() {
  return <><PageIntro eyebrow="Espacio privado" title="Plantillas KYB" description="Define qué información y documentos se piden a una contraparte, con propósito, condiciones y vigencia versionados." /><KybTemplateWorkspace /></>;
}
