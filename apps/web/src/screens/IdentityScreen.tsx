import { getRouteApi } from "@tanstack/react-router";
import { IdentityWorkspace } from "../components/IdentityWorkspace";
import { PageIntro } from "../components/ui";
const route = getRouteApi("/identity");
export function IdentityScreen() {
  const search = route.useSearch();
  return <><PageIntro eyebrow="Revisión con evidencia" title="Resolver identidad" description="Compara observaciones conservadas y registra una correspondencia revisada, con conflictos e historial." /><IdentityWorkspace initialCaseId={search.case_id ?? ""} /></>;
}
