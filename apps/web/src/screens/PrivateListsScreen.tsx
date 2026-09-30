import { PrivateListsWorkspace } from "../components/PrivateListsWorkspace";
import { PageIntro } from "../components/ui";

export function PrivateListsScreen() {
  return <><PageIntro eyebrow="Administración" title="Listas privadas" description="Administra listas propias con propósito, base legal y conservación; importa con vista previa y consulta sus versiones y los casos que deben volver a verificarse." /><PrivateListsWorkspace /></>;
}
