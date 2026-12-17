import { useSubscription } from "../components/Subscription";
import { getRouteApi } from "@tanstack/react-router";
import { CaseLibrary, DraftList } from "../components/CaseLibrary";
import { PrivateWorkspaceAccess } from "../components/PrivateWorkspace";
import { SavedCasesWorkbench } from "../components/SavedCasesWorkbench";
import { CoverageNotice, PageIntro, Panel } from "../components/ui";

const route = getRouteApi("/cases");
export function CasesScreen() {
  const search = route.useSearch();
  const { session, canEdit } = useSubscription();
  return <>
    <PageIntro eyebrow="Trabajo privado del cliente" title="Casos" description="Busca, filtra y reabre el trabajo de tu organización. Cada caso tiene una dirección estable para compartir dentro de tu espacio; los filtros no se guardan en la dirección." />
    {search.login === "failed" ? <CoverageNotice>No se completó el inicio de sesión. Vuelve a intentarlo; ningún caso se abrió con una sesión incompleta.</CoverageNotice> : null}
    {session ? <>
      <CaseLibrary />
      <Panel title="Tus borradores recuperables" subtitle="Solo tú los ves. Se guardan en el servidor mientras editas y no modifican ningún caso hasta que guardas una revisión."><DraftList /></Panel>
      {canEdit ? <details className="panel"><summary>Crear un caso con una nota del analista</summary><SavedCasesWorkbench /></details> : null}
    </> : <PrivateWorkspaceAccess />}
  </>;
}
